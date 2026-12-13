"""Envelope encryption; no cloud provider, no automatic key discovery."""

import json
from dataclasses import dataclass
from os import urandom
from typing import Protocol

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


def binding(context: AuthorizedContext, revision: int) -> bytes:
    # Canonical fixed-order array, separate domain and environment.
    return json.dumps(
        ["studgroup", "test", "university_account", 1,
         str(context.user_id), context.institution_id, str(context.group_id),
         context.selection_version, revision],
        separators=(",", ":"), ensure_ascii=True,
    ).encode("ascii")


class EnvelopeCipher:
    """No plaintext persistence. Opening is not exposed by the registration service."""

    def __init__(self, provider: KeyProvider) -> None:
        self._provider = provider

    def seal(self, credentials: Credentials, context: AuthorizedContext, revision: int) -> Envelope:
        credentials.validate()
        aad = binding(context, revision)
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

    def _key(self, envelope: Envelope, aad: bytes) -> bytes:
        if (envelope.version != 1 or envelope.algorithm != "AES-256-GCM"
                or len(envelope.nonce) != 12 or not 16 <= len(envelope.ciphertext) <= 8192):
            raise AccountError("credential_integrity_error")
        self._validate_wrapped(envelope.wrapped_key)
        key = self._provider.unwrap(envelope.wrapped_key, aad)
        if len(key) != 32:
            raise AccountError("credential_integrity_error")
        return key

    def open(self, envelope: Envelope, context: AuthorizedContext, revision: int) -> Credentials:
        aad = binding(context, revision)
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
        aad = binding(context, revision)
        try:
            dek = self._key(envelope, aad)
            # Verify the credential ciphertext too before accepting new wrapping.
            AESGCM(dek).decrypt(envelope.nonce, envelope.ciphertext, aad)
            wrapped = self._provider.wrap(dek, aad)
            self._validate_wrapped(wrapped)
            return Envelope(envelope.nonce, envelope.ciphertext, wrapped)
        except Exception:
            raise AccountError("credential_rotation_failed") from None


class SyntheticKeyProvider:
    """Process-scoped test KEK. No cloud, no persistence, no production use."""

    def __init__(self) -> None:
        self._key = AESGCM.generate_key(bit_length=256)

    def wrap(self, dek: bytes, aad: bytes) -> WrappedKey:
        nonce = urandom(12)
        return WrappedKey("synthetic-local", "1", nonce,
                          AESGCM(self._key).encrypt(nonce, dek, b"synthetic-local-v1:" + aad))

    def unwrap(self, wrapped: WrappedKey, aad: bytes) -> bytes:
        if wrapped.key_id != "synthetic-local" or wrapped.key_version != "1":
            raise AccountError("credential_integrity_error")
        return AESGCM(self._key).decrypt(
            wrapped.nonce, wrapped.ciphertext, b"synthetic-local-v1:" + aad,
        )
