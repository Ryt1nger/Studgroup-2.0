"""Envelope encryption; no cloud provider, no automatic key discovery."""

import base64
import json
import re
from dataclasses import dataclass
from os import urandom
from typing import Any, Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from studgroup_api.domain.university_account import AccountError, AuthorizedContext, Credentials


@dataclass(frozen=True, repr=False)
class WrappedKey:
    key_id: str
    key_version: str
    nonce: bytes
    ciphertext: bytes


class KeyProvider(Protocol):
    def wrap(self, dek: bytes, aad: bytes) -> WrappedKey: ...
    def unwrap(self, wrapped: WrappedKey, aad: bytes) -> bytes: ...


@dataclass(frozen=True, repr=False)
class Envelope:
    nonce: bytes
    ciphertext: bytes
    wrapped_key: WrappedKey
    version: int = 1
    algorithm: str = "AES-256-GCM"


def binding(context: AuthorizedContext, revision: int, environment: str = "test") -> bytes:
    # Canonical fixed-order array, separate domain and environment.
    return json.dumps(
        ["studgroup", environment, "university_account", 1,
         str(context.user_id), context.institution_id, str(context.group_id),
         context.selection_version, revision],
        separators=(",", ":"), ensure_ascii=True,
    ).encode("ascii")


class EnvelopeCipher:
    """No plaintext persistence. Opening is not exposed by the registration service."""

    def __init__(self, provider: KeyProvider) -> None:
        self._provider = provider
        self.environment = provider.environment if isinstance(provider, ClientKeyProvider) else "test"

    def seal(self, credentials: Credentials, context: AuthorizedContext, revision: int) -> Envelope:
        credentials.validate()
        aad = binding(context, revision, self.environment)
        dek = AESGCM.generate_key(bit_length=256)
        nonce = urandom(12)
        payload = json.dumps([credentials.login, credentials.password],
                             ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            ciphertext = AESGCM(dek).encrypt(nonce, payload, aad)
            wrapped = self._provider.wrap(dek, aad)
            self._validate_wrapped(wrapped)
            return Envelope(nonce, ciphertext, wrapped)
        except Exception:
            raise AccountError("credential_encryption_unavailable") from None

    @staticmethod
    def _validate_wrapped(wrapped: WrappedKey) -> None:
        if (not wrapped.key_id or not wrapped.key_version or len(wrapped.nonce) != 12
                or len(wrapped.ciphertext) != 48):
            raise AccountError("credential_integrity_error")

    def _key(self, envelope: Envelope, aad: bytes, maximum: int = 8192) -> bytes:
        if (envelope.version != 1 or envelope.algorithm != "AES-256-GCM"
                or len(envelope.nonce) != 12 or not 16 <= len(envelope.ciphertext) <= maximum):
            raise AccountError("credential_integrity_error")
        self._validate_wrapped(envelope.wrapped_key)
        key = self._provider.unwrap(envelope.wrapped_key, aad)
        if len(key) != 32:
            raise AccountError("credential_integrity_error")
        return key

    def seal_session(self, payload: bytes, scope: bytes) -> Envelope:
        if not payload or len(payload) > 262144:
            raise AccountError("invalid_session")
        aad = b"lk-browser-v1\x00" + scope
        dek = AESGCM.generate_key(bit_length=256)
        nonce = urandom(12)
        try:
            wrapped = self._provider.wrap(dek, aad)
            self._validate_wrapped(wrapped)
            return Envelope(nonce, AESGCM(dek).encrypt(nonce, payload, aad), wrapped)
        except Exception:
            raise AccountError("session_encryption_unavailable") from None

    def open_session(self, envelope: Envelope, scope: bytes) -> bytes:
        aad = b"lk-browser-v1\x00" + scope
        try:
            return AESGCM(self._key(envelope, aad, 262160)).decrypt(
                envelope.nonce, envelope.ciphertext, aad,
            )
        except Exception:
            raise AccountError("session_integrity_error") from None

    def open(self, envelope: Envelope, context: AuthorizedContext, revision: int) -> Credentials:
        aad = binding(context, revision, self.environment)
        try:
            payload = AESGCM(self._key(envelope, aad)).decrypt(
                envelope.nonce, envelope.ciphertext, aad,
            )
            fields = json.loads(payload)
            if (not isinstance(fields, list) or len(fields) != 2
                    or any(type(value) is not str for value in fields)):
                raise AccountError("credential_integrity_error")
            credentials = Credentials(fields[0], fields[1])
            credentials.validate()
            return credentials
        except InvalidTag:
            raise AccountError("credential_integrity_error") from None
        except Exception:
            raise AccountError("credential_integrity_error") from None

    def rewrap(self, envelope: Envelope, context: AuthorizedContext, revision: int) -> Envelope:
        """Caller must CAS the complete old envelope; no semantic revision change."""
        aad = binding(context, revision, self.environment)
        try:
            dek = self._key(envelope, aad)
            # Verify the credential ciphertext too before accepting new wrapping.
            AESGCM(dek).decrypt(envelope.nonce, envelope.ciphertext, aad)
            wrapped = self._provider.wrap(dek, aad)
            self._validate_wrapped(wrapped)
            return Envelope(envelope.nonce, envelope.ciphertext, wrapped)
        except Exception:
            raise AccountError("credential_rotation_failed") from None


TEST_KEY_ID = "synthetic-configured"
MAX_TEST_KEYS = 8


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate keyring field")
        result[key] = value
    return result


def _parse_keyring(raw: str) -> tuple[str, dict[str, bytes]]:
    """Strict, bounded secret configuration; never return input in errors."""
    try:
        if len(raw) > 4096:
            raise ValueError
        data = json.loads(raw, object_pairs_hook=_unique_object)
        if not isinstance(data, dict) or set(data) != {"active_version", "keys"}:
            raise ValueError
        active, keys = data["active_version"], data["keys"]
        if (not isinstance(active, str) or not isinstance(keys, dict)
                or not 1 <= len(keys) <= MAX_TEST_KEYS or active not in keys):
            raise ValueError
        decoded: dict[str, bytes] = {}
        for version, encoded in keys.items():
            if (not isinstance(version, str) or re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", version) is None
                    or not isinstance(encoded, str) or len(encoded) != 44):
                raise ValueError
            key = base64.b64decode(encoded, altchars=b"-_", validate=True)
            if len(key) != 32 or base64.urlsafe_b64encode(key).decode("ascii") != encoded:
                raise ValueError
            if key in decoded.values():
                raise ValueError
            decoded[version] = key
        return active, decoded
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ValueError("Invalid LK keyring configuration") from None


def validate_test_keyring(raw: str) -> None:
    _parse_keyring(raw)


class _ConfiguredProvider:
    key_id = TEST_KEY_ID

    _active: str | None
    _keys: dict[str, bytes]

    @staticmethod
    def _aad(aad: bytes, version: str) -> bytes:
        # Versions and provider identity are authenticated as well as record AAD.
        return b"studgroup-test-lk-kek-v1\x00" + version.encode("ascii") + b"\x00" + aad

    def wrap(self, dek: bytes, aad: bytes) -> WrappedKey:
        version = self._active
        if version is None or len(dek) != 32:
            raise AccountError("credential_encryption_unavailable")
        nonce = urandom(12)
        return WrappedKey(self.key_id, version, nonce,
                          AESGCM(self._keys[version]).encrypt(nonce, dek, self._aad(aad, version)))

    def unwrap(self, wrapped: WrappedKey, aad: bytes) -> bytes:
        if wrapped.key_id != self.key_id or wrapped.key_version not in self._keys:
            raise AccountError("credential_integrity_error")
        try:
            return AESGCM(self._keys[wrapped.key_version]).decrypt(
                wrapped.nonce, wrapped.ciphertext, self._aad(aad, wrapped.key_version),
            )
        except (InvalidTag, ValueError):
            raise AccountError("credential_integrity_error") from None


class SyntheticKeyProvider(_ConfiguredProvider):
    """Explicit test-only KEKs; restart-stable when the same secret is injected.

    No automatic key generation, no disk writes, no cloud, no legacy fallback.
    An absent configuration permits metadata/delete operations but not wrapping.
    """

    def __init__(self, raw: str | None, *, environment: str) -> None:
        if environment != "test":
            raise ValueError("Synthetic LK keyring requires test environment")
        if raw is None:
            self._active: str | None = None
            self._keys: dict[str, bytes] = {}
        else:
            try:
                self._active, self._keys = _parse_keyring(raw)
            except ValueError:
                raise ValueError("Invalid synthetic LK keyring configuration") from None


class ClientKeyProvider(_ConfiguredProvider):
    key_id = "studgroup-client-lk"

    def __init__(self, raw: str, *, environment: str = "production") -> None:
        if environment not in {"staging", "production"}:
            raise ValueError("Unexpected client environment")
        self.environment = environment
        self._active, self._keys = _parse_keyring(raw)

    @staticmethod
    def _aad(aad: bytes, version: str) -> bytes:
        return b"studgroup-client-lk-kek-v1\x00" + version.encode("ascii") + b"\x00" + aad
