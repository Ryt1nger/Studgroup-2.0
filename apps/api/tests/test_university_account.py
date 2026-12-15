"""Synthetic only; no external DB, provider or LK access."""

from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from os import urandom
from typing import TypeVar
from uuid import UUID, uuid4

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from studgroup_api.adapters.university_account_crypto import (
    EnvelopeCipher,
    WrappedKey,
)
from studgroup_api.application.university_account import Mutation, UniversityAccountService
from studgroup_api.domain.university_account import (
    DOCUMENTS,
    AccountError,
    AccountState,
    AuthorizedContext,
    ConsentInput,
    ConsentStatus,
    Credentials,
    Operation,
    SessionProof,
)

T = TypeVar("T")
USER = UUID(int=1)
OTHER = UUID(int=2)
INSTITUTION = "ranepa"
CONTEXT = AuthorizedContext(USER, INSTITUTION, UUID(int=4))
PROOF = SessionProof("synthetic-session-only", CONTEXT.session_id)
CREDS = Credentials("synthetic-user", "  synthetic-Ж🔑\n  ")
CONSENTS = tuple(ConsentInput(d.purpose, d.version, d.digest, True) for d in DOCUMENTS)


class TestKeys:
    __test__ = False

    def __init__(self) -> None:
        self.keys = {"1": AESGCM.generate_key(bit_length=256)}
        self.active = "1"
        self.fail = False
        self.wrap_count = 0

    @staticmethod
    def aad(aad: bytes, version: str) -> bytes:
        return b"test-wrap\x00" + version.encode("ascii") + b"\x00" + aad

    def wrap(self, dek: bytes, aad: bytes) -> WrappedKey:
        if self.fail:
            raise RuntimeError("synthetic provider unavailable")
        self.wrap_count += 1
        nonce = urandom(12)
        return WrappedKey("test-only", self.active, nonce,
                          AESGCM(self.keys[self.active]).encrypt(
                              nonce, dek, self.aad(aad, self.active)))

    def unwrap(self, wrapped: WrappedKey, aad: bytes) -> bytes:
        if self.fail or wrapped.key_id != "test-only" or wrapped.key_version not in self.keys:
            raise RuntimeError("synthetic key unavailable")
        return AESGCM(self.keys[wrapped.key_version]).decrypt(
            wrapped.nonce, wrapped.ciphertext, self.aad(aad, wrapped.key_version))

    def rotate(self) -> None:
        self.keys["2"] = AESGCM.generate_key(bit_length=256)
        self.active = "2"


class Repo:
    def __init__(self) -> None:
        self.context = CONTEXT
        self.valid = True
        self.fail_apply = False
        self.accounts: dict[UUID, Mutation] = {}
        self.operations: dict[tuple[UUID, UUID], Operation] = {}
        self.events = []
        self.progress = "university_account"

    def authorize(self, proof: SessionProof) -> AuthorizedContext:
        if not self.valid or proof.token != PROOF.token:
            raise AccountError("session_invalid")
        if proof.context_id != self.context.session_id:
            raise AccountError("session_context_mismatch")
        return self.context

    def state(self, context: AuthorizedContext) -> AccountState:
        item = self.accounts.get(context.user_id)
        return item.state if item else AccountState()

    def operation(self, context: AuthorizedContext, operation_id: UUID) -> Operation | None:
        return self.operations.get((context.user_id, operation_id))

    def apply(self, context: AuthorizedContext, mutation: Mutation) -> None:
        key = context.user_id
        assert self.state(context).revision == mutation.operation.expected_revision
        self.operations[key, mutation.operation.operation_id] = mutation.operation
        if mutation.progress_hint is not None:
            self.accounts[key] = mutation
            self.events.extend(mutation.events)
            self.progress = mutation.progress_hint
        if self.fail_apply:
            raise RuntimeError("synthetic transaction abort")


class Store:
    def __init__(self) -> None:
        self.repo = Repo()
        self.before_next: Callable[[Repo], None] | None = None

    def run_transaction(self, callback: Callable[[Repo], T]) -> T:
        if self.before_next is not None:
            hook, self.before_next = self.before_next, None
            hook(self.repo)
        isolated = deepcopy(self.repo)
        result = callback(isolated)
        self.repo = isolated
        return result


@pytest.fixture
def setup():
    store = Store()
    keys = TestKeys()
    cipher = EnvelopeCipher(keys)
    service = UniversityAccountService(store, cipher, environment="test", enabled=True)
    return store, keys, cipher, service


def test_seal_roundtrip_and_randomization(setup):
    _, _, cipher, _ = setup
    a = cipher.seal(CREDS, CONTEXT, 1)
    b = cipher.seal(CREDS, CONTEXT, 1)
    assert a != b
    assert a.nonce != b.nonce
    assert cipher.open(a, CONTEXT, 1) == CREDS
    assert CREDS.login.encode() not in a.ciphertext
    assert CREDS.password.encode() not in a.ciphertext
    assert CREDS.login not in repr(CREDS)
    assert CREDS.password not in repr(CREDS)
    assert CREDS.login not in repr(a)


@pytest.mark.parametrize("context,revision", [
    (replace(CONTEXT, user_id=OTHER), 1),
    (replace(CONTEXT, institution_id="other"), 1),
    (CONTEXT, 2),
])
def test_record_binding(setup, context, revision):
    _, _, cipher, _ = setup
    sealed = cipher.seal(CREDS, CONTEXT, 1)
    with pytest.raises(AccountError, match="credential_integrity_error"):
        cipher.open(sealed, context, revision)


@pytest.mark.parametrize("part", ["nonce", "ciphertext", "wrapped_nonce", "wrapped_dek",
                                 "key_id", "key_version", "algorithm", "version"])
def test_tamper(setup, part):
    _, _, cipher, _ = setup
    e = cipher.seal(CREDS, CONTEXT, 1)
    def flip(value: bytes) -> bytes:
        return bytes([value[0] ^ 1]) + value[1:]

    if part in {"nonce", "ciphertext"}:
        e = replace(e, **{part: flip(getattr(e, part))})
    elif part == "wrapped_nonce":
        e = replace(e, wrapped_key=replace(e.wrapped_key, nonce=flip(e.wrapped_key.nonce)))
    elif part == "wrapped_dek":
        e = replace(e, wrapped_key=replace(e.wrapped_key,
                                           ciphertext=flip(e.wrapped_key.ciphertext)))
    elif part in {"key_id", "key_version"}:
        e = replace(e, wrapped_key=replace(e.wrapped_key, **{part: "unknown"}))
    elif part == "algorithm":
        e = replace(e, algorithm="none")
    else:
        e = replace(e, version=2)
    with pytest.raises(AccountError, match="credential_integrity_error"):
        cipher.open(e, CONTEXT, 1)


def test_rotation(setup):
    _, keys, cipher, _ = setup
    original = cipher.seal(CREDS, CONTEXT, 1)
    keys.rotate()
    rotated = cipher.rewrap(original, CONTEXT, 1)
    assert rotated.ciphertext == original.ciphertext
    assert rotated.wrapped_key.key_version == "2"
    del keys.keys["1"]
    assert cipher.open(rotated, CONTEXT, 1) == CREDS
    with pytest.raises(AccountError, match="credential_integrity_error"):
        cipher.open(original, CONTEXT, 1)


def test_save_update_delete_and_replay(setup):
    store, keys, cipher, service = setup
    save_id = uuid4()
    initial = service.state(PROOF)
    assert initial.revision == 0
    assert initial.credentials_status == "not_saved"
    assert len(service.documents(PROOF)) == 2
    saved = service.save(PROOF, CREDS, CONSENTS, 0, save_id)
    assert saved.revision == 1
    assert saved.verification_status == "not_verified"
    assert saved.storage_consent_status == ConsentStatus.ACCEPTED
    assert saved.access_consent_status == ConsentStatus.ACCEPTED
    assert store.repo.progress == "bot_connection"
    assert len(store.repo.events) == 2
    assert keys.wrap_count == 1
    assert service.save(PROOF, CREDS, CONSENTS, 0, save_id) == saved
    assert keys.wrap_count == 1
    old = store.repo.accounts[USER]
    assert old.envelope is not None
    assert cipher.open(old.envelope, CONTEXT, 1) == CREDS
    # Simulate the future trusted verifier, not a feature of this module.
    store.repo.accounts[USER] = replace(old, state=replace(old.state, verified_revision=1))
    updated = service.save(PROOF, CREDS, CONSENTS, 1, uuid4())
    assert updated.revision == 2
    assert updated.verification_status == "not_verified"
    assert len(store.repo.events) == 4
    delete_id = uuid4()
    keys.fail = True
    deleted = service.delete(PROOF, 2, delete_id)
    assert deleted.revision == 3
    assert deleted.credentials_status == "not_saved"
    assert deleted.storage_consent_status == ConsentStatus.WITHDRAWN
    assert deleted.access_consent_status == ConsentStatus.WITHDRAWN
    assert store.repo.accounts[USER].envelope is None
    assert store.repo.progress == "university_account"
    assert len(store.repo.events) == 6
    assert all(e.event_type == "withdrawn" and e.related_acceptance_id
               for e in store.repo.events[-2:])
    assert service.delete(PROOF, 2, delete_id) == deleted
    assert service.save(PROOF, CREDS, CONSENTS, 0, save_id) == deleted
    assert service.delete(PROOF, 3, uuid4()) == deleted
    assert len(store.repo.events) == 6


@pytest.mark.parametrize("consents", [
    (),
    CONSENTS[:1],
    (CONSENTS[0], CONSENTS[0]),
    (replace(CONSENTS[0], accepted=False), CONSENTS[1]),
    (replace(CONSENTS[0], document_sha256="0" * 64), CONSENTS[1]),
    (CONSENTS[0], replace(CONSENTS[1], version="stale")),
])
def test_separate_consents_required(setup, consents):
    store, keys, _, service = setup
    with pytest.raises(AccountError, match="university_consent_required"):
        service.save(PROOF, CREDS, consents, 0, uuid4())
    assert not store.repo.accounts
    assert keys.wrap_count == 0


@pytest.mark.parametrize("credentials", [
    Credentials("", "x"), Credentials(" x", "x"), Credentials("x\n", "x"),
    Credentials("x" * 257, "x"), Credentials("x", ""), Credentials("x", "\x00"),
    Credentials("x", "Ж" * 513), Credentials("x", "\ud800"),
])
def test_format_bounds(setup, credentials):
    _, _, _, service = setup
    with pytest.raises(AccountError, match="validation_error"):
        service.save(PROOF, credentials, CONSENTS, 0, uuid4())


def test_auth_cas_and_operation_conflict(setup):
    store, keys, _, service = setup
    with pytest.raises(AccountError, match="session_context_mismatch"):
        service.save(replace(PROOF, context_id=uuid4()), CREDS, CONSENTS, 0, uuid4())
    assert keys.wrap_count == 0
    operation = uuid4()
    service.save(PROOF, CREDS, CONSENTS, 0, operation)
    with pytest.raises(AccountError, match="university_account_revision_conflict"):
        service.save(PROOF, CREDS, CONSENTS, 0, uuid4())
    with pytest.raises(AccountError, match="operation_id_conflict"):
        service.delete(PROOF, 0, operation)
    store.repo.valid = False
    with pytest.raises(AccountError, match="session_invalid"):
        service.delete(PROOF, 1, uuid4())


def test_recheck_after_encryption(setup, monkeypatch):
    store, _, cipher, service = setup
    real = cipher.seal

    def revoke(*args):
        result = real(*args)
        store.repo.valid = False
        return result

    monkeypatch.setattr(cipher, "seal", revoke)
    with pytest.raises(AccountError, match="session_invalid"):
        service.save(PROOF, CREDS, CONSENTS, 0, uuid4())
    assert not store.repo.accounts
    assert not store.repo.events


def test_provider_and_transaction_failure_are_atomic(setup):
    store, keys, _, service = setup
    keys.fail = True
    with pytest.raises(AccountError, match="credential_encryption_unavailable"):
        service.save(PROOF, CREDS, CONSENTS, 0, uuid4())
    assert not store.repo.accounts
    keys.fail = False
    store.repo.fail_apply = True
    with pytest.raises(RuntimeError, match="synthetic transaction abort"):
        service.save(PROOF, CREDS, CONSENTS, 0, uuid4())
    assert not store.repo.accounts
    assert not store.repo.events
    assert not store.repo.operations
    assert store.repo.progress == "university_account"


@pytest.mark.parametrize("environment,enabled", [("production", True), ("local", True),
                                                  ("test", False)])
def test_gate(setup, environment, enabled):
    store, _, cipher, _ = setup
    with pytest.raises(AccountError, match="registration_disabled"):
        UniversityAccountService(store, cipher, environment=environment, enabled=enabled)


def test_outdated_consent_requires_reacceptance(setup):
    store, _, _, service = setup
    service.save(PROOF, CREDS, CONSENTS, 0, uuid4())
    current = store.repo.accounts[USER]
    acceptance = current.state.access.acceptance
    assert acceptance is not None
    stale = replace(current.state.access, acceptance=replace(acceptance, version="old"))
    store.repo.accounts[USER] = replace(
        current, state=replace(current.state, access=stale, verified_revision=1),
    )
    result = service.state(PROOF)
    assert result.credentials_status == "saved"
    assert result.storage_consent_status == ConsentStatus.ACCEPTED
    assert result.access_consent_status == ConsentStatus.REQUIRED
    assert result.verification_status == "not_verified"
    restored = service.save(PROOF, CREDS, CONSENTS, 1, uuid4())
    assert restored.access_consent_status == ConsentStatus.ACCEPTED
    assert restored.verification_status == "not_verified"


def test_reject_cross_owner_consent_evidence(setup):
    store, _, _, service = setup
    service.save(PROOF, CREDS, CONSENTS, 0, uuid4())
    current = store.repo.accounts[USER]
    acceptance = current.state.storage.acceptance
    assert acceptance is not None
    foreign = replace(current.state.storage, acceptance=replace(acceptance, user_id=OTHER))
    store.repo.accounts[USER] = replace(current, state=replace(current.state, storage=foreign))
    with pytest.raises(AccountError, match="account_invariant"):
        service.state(PROOF)
    with pytest.raises(AccountError, match="account_invariant"):
        service.save(PROOF, CREDS, CONSENTS, 1, uuid4())
    with pytest.raises(AccountError, match="account_invariant"):
        service.delete(PROOF, 1, uuid4())


def test_revision_rechecked_after_encryption(setup, monkeypatch):
    store, _, cipher, service = setup
    service.save(PROOF, CREDS, CONSENTS, 0, uuid4())
    real = cipher.seal

    def competing_delete(*args):
        result = real(*args)
        service.delete(PROOF, 1, uuid4())
        return result

    monkeypatch.setattr(cipher, "seal", competing_delete)
    with pytest.raises(AccountError, match="university_account_revision_conflict"):
        service.save(PROOF, CREDS, CONSENTS, 1, uuid4())
    assert service.state(PROOF).revision == 2
    assert service.state(PROOF).credentials_status == "not_saved"
    assert store.repo.accounts[USER].envelope is None


def test_client_account_requires_real_documents_and_separate_restart_stable_keys():
    import base64
    import json

    from studgroup_api.adapters.university_account_crypto import (
        ClientKeyProvider,
        SyntheticKeyProvider,
    )

    raw = json.dumps({"active_version": "a", "keys": {"a": base64.urlsafe_b64encode(urandom(32)).decode()}})
    cipher = EnvelopeCipher(ClientKeyProvider(raw))
    store = Store()
    service = UniversityAccountService(store, cipher, environment="production", enabled=True)
    with pytest.raises(AccountError, match="university_consent_required"):
        service.save(PROOF, CREDS, CONSENTS, 0, uuid4())
    docs = service.documents(PROOF)
    accepts = tuple(ConsentInput(d.purpose, d.version, d.digest, True) for d in docs)
    saved = service.save(PROOF, CREDS, accepts, 0, uuid4())
    assert saved.storage_consent_status == saved.access_consent_status == ConsentStatus.ACCEPTED
    assert saved.verification_status == "not_verified"
    assert store.repo.progress == "bot_connection"
    assert all(not e.synthetic for e in store.repo.events)
    sealed = cipher.seal(CREDS, CONTEXT, 1)
    assert EnvelopeCipher(ClientKeyProvider(raw)).open(sealed, CONTEXT, 1) == CREDS
    with pytest.raises(AccountError):
        EnvelopeCipher(SyntheticKeyProvider(raw, environment="test")).open(sealed, CONTEXT, 1)
    service.delete(PROOF, 1, uuid4())
    assert all(not e.synthetic for e in store.repo.events)


def test_client_exchange_never_accepts_pilot_consent_or_invalid_signature():
    from unittest.mock import Mock

    from studgroup_api.application.registration import RegistrationService
    from studgroup_api.domain.registration import (
        PILOT_CONSENT_VERSION,
        RegistrationCode,
        RegistrationError,
    )

    store = Mock()
    service = RegistrationService(store, "fixture", consent_version=None)
    with pytest.raises(RegistrationError) as exc:
        service.authenticate("invalid", PILOT_CONSENT_VERSION, True, None, None)
    assert exc.value.code == RegistrationCode.CONSENT_REQUIRED
    with pytest.raises(RegistrationError) as exc:
        service.authenticate("invalid", None, False, None, None)
    assert exc.value.code == RegistrationCode.INVALID_PROOF
    store.run_transaction.assert_not_called()
