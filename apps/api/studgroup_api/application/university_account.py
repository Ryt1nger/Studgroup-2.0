"""LK service using the existing registration transaction boundary."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic
from typing import Protocol, TypeVar
from uuid import UUID, uuid4

from studgroup_api.adapters.ranepa_registration import PageFactory, check_login
from studgroup_api.adapters.university_account_crypto import Envelope, EnvelopeCipher
from studgroup_api.application.registration import RegistrationService
from studgroup_api.domain.registration import RegistrationCode, RegistrationError
from studgroup_api.domain.registration_store import RegistrationRepository
from studgroup_api.domain.university_account import (
    CLIENT_DOCUMENTS,
    DOCUMENTS,
    AccountError,
    AccountState,
    AccountView,
    AuthorizedContext,
    ConsentEvent,
    ConsentInput,
    ConsentSlot,
    ConsentStatus,
    Credentials,
    Document,
    Operation,
    Purpose,
    SessionProof,
    check_operation,
    check_revision,
    next_revision,
    validate_consents,
    validate_owner,
    validate_revision,
    view,
)

T = TypeVar("T")


@dataclass(frozen=True)
class Mutation:
    state: AccountState
    operation: Operation
    events: tuple[ConsentEvent, ...]
    envelope: Envelope | None = field(repr=False)
    # This is a recomputation input, NOT an independent progress controller.
    progress_hint: str | None = None


class UniversityAccountRepository(Protocol):
    def authorize(self, proof: SessionProof) -> AuthorizedContext:
        """Reuse active registration session + context + approved RANEPA group.

        Must run in this transaction; reject revoked/expired/mismatched sessions,
        unsupported institution and ineligible registration step. Authorize from
        server state only; no client-supplied user/institution IDs.
        """
        ...

    def state(self, context: AuthorizedContext) -> AccountState:
        """Return owned state, including active consent evidence; no plaintext."""
        ...

    def operation(self, context: AuthorizedContext, operation_id: UUID) -> Operation | None:
        """Look up user-scoped operation (including after credential deletion)."""
        ...

    def apply(self, context: AuthorizedContext, mutation: Mutation) -> None:
        """Atomically persist state, ciphertext/delete, consent events and operation.

        Use same transaction for auth, revision CAS and recomputation of shared
        progress. Recheck ownership/invariants. For absent deletion with no hint,
        record operation only. No external calls or independent commit.
        """
        ...


class UniversityAccountStore(Protocol):
    def run_transaction(self, callback: Callable[[UniversityAccountRepository], T]) -> T:
        """Serializable; retry only confirmed aborts, never unknown commit outcome."""
        ...


class UniversityAccountService:
    def __init__(
        self, store: UniversityAccountStore, cipher: EnvelopeCipher,
        *, environment: str, enabled: bool, login_page: PageFactory | None = None,
    ) -> None:
        if (environment not in {"test", "production", "staging"} or enabled is not True
                or cipher.environment != environment or (environment != "test" and login_page is not None)):
            raise AccountError("registration_disabled")
        self._store = store
        self._cipher = cipher
        self._login_page = login_page
        self._synthetic = environment == "test"
        self._documents = DOCUMENTS if self._synthetic else CLIENT_DOCUMENTS

    def documents(self, proof: SessionProof) -> tuple[Document, ...]:
        def read(repo: UniversityAccountRepository) -> tuple[Document, ...]:
            repo.authorize(proof)
            return self._documents
        return self._store.run_transaction(read)

    def state(self, proof: SessionProof, save_id: UUID | None = None) -> AccountView:
        def read(repo: UniversityAccountRepository) -> AccountView:
            context = repo.authorize(proof)
            state = repo.state(context)
            validate_owner(state, context)
            if save_id is not None:
                saved = repo.operation(context, save_id)
                if saved is None or saved.action != "save":
                    raise AccountError("operation_id_conflict")
                check_revision(state, saved.applied_revision)
            return view(state)
        return self._store.run_transaction(read)

    @staticmethod
    def _check_request(expected: int, operation_id: UUID) -> None:
        validate_revision(expected)
        if not isinstance(operation_id, UUID):
            raise AccountError("validation_error")

    def save(
        self, proof: SessionProof, credentials: Credentials, consents: tuple[ConsentInput, ...],
        expected: int, operation_id: UUID,
    ) -> AccountView:
        self._check_request(expected, operation_id)
        credentials.validate()
        validate_consents(consents, self._documents)

        def preflight(
            repo: UniversityAccountRepository,
        ) -> tuple[AuthorizedContext, AccountState, bool]:
            context = repo.authorize(proof)
            state = repo.state(context)
            validate_owner(state, context)
            replay = check_operation(repo.operation(context, operation_id), "save", expected)
            if not replay:
                check_revision(state, expected)
            return context, state, replay

        context, state, replay = self._store.run_transaction(preflight)
        if replay:
            return view(state)

        revision = next_revision(expected)
        if self._login_page is not None:
            if context.institution_id != "ranepa" or context.group_id is None:
                raise RegistrationError(RegistrationCode.INSTITUTION_NOT_SUPPORTED)
            check_login(self._login_page, credentials)
        # Crypto outside retryable transaction; no KMS call inside commit callback.
        envelope = self._cipher.seal(credentials, context, revision)

        def commit(repo: UniversityAccountRepository) -> AccountView:
            current_context, current, repeated = preflight(repo)
            if current_context != context:
                raise AccountError("session_context_mismatch")
            if repeated:
                return view(current)
            validate_consents(consents, self._documents)
            now = datetime.now(UTC)
            events = tuple(
                ConsentEvent(uuid4(), context.user_id, context.institution_id,
                             context.session_id, doc.purpose, doc.version, doc.digest,
                             "accepted", now, operation_id, synthetic=self._synthetic)
                for doc in self._documents
            )
            accepted = {event.purpose: ConsentSlot(ConsentStatus.ACCEPTED, event)
                        for event in events}
            updated = AccountState(
                revision, True, None, accepted[Purpose.STORAGE], accepted[Purpose.ACCESS],
            )
            repo.apply(context, Mutation(
                updated, Operation(operation_id, "save", expected, revision),
                events, envelope, "bot_connection",
            ))
            return view(updated)

        return self._store.run_transaction(commit)

    def delete(
        self, proof: SessionProof, expected: int, operation_id: UUID,
    ) -> AccountView:
        self._check_request(expected, operation_id)

        def commit(repo: UniversityAccountRepository) -> AccountView:
            context = repo.authorize(proof)
            state = repo.state(context)
            validate_owner(state, context)
            if check_operation(repo.operation(context, operation_id), "delete", expected):
                return view(state)
            check_revision(state, expected)
            if not state.saved:
                repo.apply(context, Mutation(
                    state, Operation(operation_id, "delete", expected, expected), (), None,
                ))
                return view(state)
            revision = next_revision(expected)
            now = datetime.now(UTC)
            events = []
            for slot in (state.storage, state.access):
                original = slot.acceptance
                if (original is None or original.user_id != context.user_id
                        or original.institution_id != context.institution_id):
                    raise AccountError("account_invariant")
                events.append(ConsentEvent(
                    uuid4(), context.user_id, context.institution_id, context.session_id,
                    original.purpose, original.version, original.document_sha256,
                    "withdrawn", now, operation_id, original.event_id, synthetic=self._synthetic,
                ))
            withdrawn = ConsentSlot(ConsentStatus.WITHDRAWN)
            updated = AccountState(revision, False, None, withdrawn, withdrawn)
            repo.apply(context, Mutation(
                updated, Operation(operation_id, "delete", expected, revision),
                tuple(events), None, "university_account",
            ))
            return view(updated)

        return self._store.run_transaction(commit)


class RegistrationAccountTransaction:
    """Adapter over the already-open registration transaction; never commits."""

    def __init__(self, registration: RegistrationService, repo: RegistrationRepository) -> None:
        self._registration = registration
        self._repo = repo

    def authorize(self, proof: SessionProof) -> AuthorizedContext:
        context = str(proof.context_id) if proof.context_id is not None else None
        auth, selection = self._registration.require_active_group(
            self._repo, proof.token, context,
        )
        if selection.group.institution_id != "ranepa":
            raise RegistrationError(RegistrationCode.INSTITUTION_NOT_SUPPORTED)
        return AuthorizedContext(
            auth.user_id, selection.group.institution_id, auth.id,
            selection.group.id, selection.version,
        )

    def state(self, context: AuthorizedContext) -> AccountState:
        return self._repo.university_account_state(context.user_id, context.institution_id)

    def operation(self, context: AuthorizedContext, operation_id: UUID) -> Operation | None:
        return self._repo.university_account_operation(context.user_id, operation_id)

    def apply(self, context: AuthorizedContext, mutation: Mutation) -> None:
        self._repo.apply_university_account(context, mutation)


class RegistrationAccountStore:
    """Only adapts callbacks; the existing RegistrationStore owns all transactions."""

    def __init__(self, registration: RegistrationService) -> None:
        self._registration = registration

    def run_transaction(self, callback: Callable[[UniversityAccountRepository], T]) -> T:
        return self._registration.database.run_transaction(
            lambda repo: callback(RegistrationAccountTransaction(self._registration, repo)),
            # Serial authorization, receipts, consent pair, encrypted envelope
            # and job generation must fit the same atomic commit.
            deadline=monotonic() + 8.0,
        )
