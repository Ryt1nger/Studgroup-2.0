"""Final registration and current authorization, independent of stored UI progress."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Literal, TypeVar
from uuid import UUID

from studgroup_api.application.client_admission import (
    fresh_chat,
    valid_collection,
    valid_enrollment,
)
from studgroup_api.application.registration import RegistrationService
from studgroup_api.application.telegram_connection_budget import phase_deadline, request_budget
from studgroup_api.domain.bootstrap import RECEIPT, JobStatus, JobView
from studgroup_api.domain.health import DependencyUnavailable
from studgroup_api.domain.registration import (
    RegistrationCode,
    RegistrationError,
    RegistrationState,
    RegistrationStep,
)
from studgroup_api.domain.telegram_connection import (
    Binding,
    ConnectionCode,
    ConnectionError,
    Installation,
    Selection,
)
from studgroup_api.domain.university_account import ConsentStatus, view
from studgroup_api.storage.bootstrap_pg import PublicQueue
from studgroup_api.storage.bootstrap_ydb import (
    TABLE,
    current_task,
    ensure_personal,
    job_view,
    task_from,
)
from studgroup_api.storage.telegram_connection_pg import PostgresTelegramGroups
from studgroup_api.storage.telegram_connection_ydb import YdbTelegramTransaction
from studgroup_api.storage.ydb import YdbStore
from studgroup_api.storage.ydb_repository import YdbRepository, timestamp
from studgroup_api.telegram_connection_boundary import current_prerequisites

T = TypeVar("T")


@dataclass(frozen=True)
class PreparationState:
    shared: JobView
    personal: JobView
    registration_complete: bool
    access_scope: Literal["registration", "product"]
    can_complete: bool
    blockers: tuple[str, ...]


@dataclass(frozen=True)
class SharedSnapshot:
    job: JobView
    receipt: str
    binding: Binding | None


@dataclass(frozen=True)
class Decision:
    state: RegistrationState
    preparation: PreparationState


def no_session_resolution(repo: YdbRepository, session_id: UUID) -> Selection:
    # Only use the existing adapter's read-only membership methods. The
    # caller independently authenticates inside this same native transaction.
    raise RuntimeError("Membership reader cannot resolve sessions")


class BootstrapService:
    def __init__(
        self, registration: RegistrationService, store: YdbStore,
        public: PublicQueue, groups: PostgresTelegramGroups,
    ) -> None:
        self.registration = registration
        self.store = store
        self.public = public
        self.groups = groups

    def _shared(self, group_id: UUID) -> SharedSnapshot:
        job, receipt = self.public.snapshot(group_id)
        return SharedSnapshot(job, receipt, self.groups.binding(group_id))

    def _native(self, callback: Callable[[YdbRepository], T]) -> T:
        def checked(repo: YdbRepository) -> T:
            self.store.check_version(repo)
            if isinstance(repo, YdbRepository):
                repo.reuse_snapshot_reads()
            return callback(repo)

        return self.store.run_native(checked, deadline=phase_deadline(seconds=5.5))

    def _inspect(
        self, token: str | None, context: str | None, *, complete: bool = False, reconcile: bool = False,
    ) -> Decision:
        def initial(repo: YdbRepository) -> RegistrationState:
            auth = self.registration.require_session(repo, token, context)
            state = repo.state(auth)
            if reconcile and state.academic_group is not None:
                ensure_personal(repo, auth.user_id, datetime.now(UTC))
            return state

        first = self._native(initial)
        if first.academic_group is None:
            if complete:
                raise RegistrationError(RegistrationCode.PREPARATION_REQUIRED)
            return Decision(first, PreparationState(
                JobView(), JobView(), False, "registration", False, ("academic_group_required",),
            ))
        group_id = first.academic_group.id
        if reconcile:
            self.public.ensure(group_id)
        shared = self._shared(group_id)

        def finish(repo: YdbRepository) -> Decision:
            auth, selection = self.registration.require_active_group(repo, token, context)
            state = repo.state(auth)
            if selection.group.id != group_id or state.user_id != first.user_id:
                raise RegistrationError(RegistrationCode.CONTEXT_MISMATCH)
            row = repo.one(TABLE, str(auth.user_id))
            task = current_task(repo, auth.user_id)
            personal = job_view(row) if row is not None and task_from(row) == task else JobView()
            blockers = []
            if shared.job.status != JobStatus.SUCCEEDED or not RECEIPT.fullmatch(shared.receipt):
                blockers.append("public_data_pending")
            if personal.status != JobStatus.SUCCEEDED:
                blockers.append("personal_data_pending")
            account = repo.university_account_state(auth.user_id, selection.group.institution_id)
            lk = view(account)
            if lk.storage_consent_status != ConsentStatus.ACCEPTED or lk.access_consent_status != ConsentStatus.ACCEPTED:
                blockers.append("university_consent_required")
            if not account.saved or account.verified_revision != account.revision:
                blockers.append("university_verification_required")
            if self.registration.consent_version is None:
                # The worker must publish independent proof for this exact user,
                # selection, account revision and both active consents.
                now = datetime.now(UTC)
                academic = repo.one("client_enrollment", str(auth.user_id))
                if academic:
                    academic = {**academic, "valid_until": timestamp(academic["valid_until"])}
                if not valid_enrollment(academic, row, account, auth.user_id, group_id, selection.version, now):
                    blockers.append("academic_enrollment_required")
                collection = repo.one("personal_collection", str(auth.user_id))
                if collection:
                    collection = {**collection, "expires_at": timestamp(collection["expires_at"])}
                if personal.status == JobStatus.SUCCEEDED and not valid_collection(
                    collection, row, academic, account.revision, selection.version, now,
                ):
                    blockers.append("personal_evidence_changed")
                chat = repo.one("telegram_onboarding", str(auth.user_id))
                if chat:
                    chat = {**chat, "checked_at": timestamp(chat["checked_at"])}
                namespace = "telegram:" + self.registration.signing_key.partition(":")[0]
                membership_valid = (
                    shared.binding is not None and shared.binding.installation == Installation.ACTIVE
                    and fresh_chat(chat, namespace, auth.user_id, group_id, selection.version,
                                   account.revision, shared.binding.chat_id, now)
                )
            else:
                proof = None
                try:
                    proof = current_prerequisites(repo, auth.user_id, group_id, selection.version)
                except ConnectionError as exc:
                    if exc.code not in {ConnectionCode.CONSENTS_REQUIRED, ConnectionCode.LK_REQUIRED,
                                        ConnectionCode.ENROLLMENT_REQUIRED}:
                        raise
                    blockers.append("academic_enrollment_required")
                # Tie the successful personal preparation to the same trusted
                # verification and enrollment generation consumed by Agent 06.
                if row is not None and personal.status == JobStatus.SUCCEEDED:
                    evidence_rows = repo.select("telegram_synthetic_prerequisites", {
                        "user_id": str(auth.user_id), "group_id": str(group_id),
                    })
                    if (not RECEIPT.fullmatch(row["data_revision"]) or len(evidence_rows) != 1
                            or evidence_rows[0]["verification_revision"] != row["verification_revision"]
                            or evidence_rows[0]["enrollment_revision"] != row["enrollment_revision"]):
                        blockers.append("personal_evidence_changed")
                membership_valid = False
                binding = shared.binding
                if binding is not None and binding.installation == Installation.ACTIVE and proof is not None:
                    membership = YdbTelegramTransaction(repo, no_session_resolution, no_session_resolution)
                    e = membership.evidence(auth.user_id, group_id)
                    now = datetime.now(UTC)
                    membership_valid = (
                        e is not None
                        and e.selection_revision == selection.version
                        and e.authorization_revision == proof.authorization_revision
                        and e.binding_revision == binding.revision and e.epoch == binding.epoch
                        and e.checked_at <= now < e.expires_at
                        and e.expires_at - e.checked_at <= timedelta(minutes=5)
                        and e.member_epoch == membership.member_epoch(auth.user_id, group_id)
                        and not membership.pending_changes(binding.chat_id)
                    )
            if not membership_valid:
                blockers.append("telegram_membership_required")
            ready = not blockers
            if complete and not ready:
                raise RegistrationError(RegistrationCode.PREPARATION_REQUIRED)
            if complete and not state.registration_complete:
                # The marker is historical completion, never a permanent
                # permission. A concurrent LK/member revocation conflicts on
                # the YDB reads; PG is rechecked after commit below.
                repo.insert("registration_completions", {
                    "user_id": str(auth.user_id), "group_id": str(group_id),
                    "selection_version": selection.version, "completed_at": datetime.now(UTC),
                })
                state = replace(state, registration_complete=True, next_step=RegistrationStep.COMPLETED)
            if state.registration_complete:
                state = replace(state, next_step=RegistrationStep.COMPLETED)
            elif membership_valid and personal.status == JobStatus.SUCCEEDED and not any(
                code in blockers for code in ("university_consent_required", "university_verification_required",
                                              "academic_enrollment_required", "personal_evidence_changed")
            ):
                state = replace(state, next_step=RegistrationStep.PREPARATION)
            scope: Literal["registration", "product"] = "product" if state.registration_complete and ready else "registration"
            state = replace(state, access_scope=scope)
            return Decision(state, PreparationState(
                shared.job, personal, state.registration_complete, scope, ready, tuple(blockers),
            ))

        decision = self._native(finish)
        # No distributed transaction: a changed shared snapshot cannot yield
        # a positive access response. Never compensate-delete the completion
        # marker or binding after a confirmed commit.
        if decision.preparation.can_complete and self._shared(group_id) != shared:
            if complete:
                raise RegistrationError(RegistrationCode.PREPARATION_REQUIRED)
            return Decision(
                replace(decision.state, access_scope="registration"),
                replace(decision.preparation, can_complete=False, access_scope="registration",
                        blockers=("shared_evidence_changed",)),
            )
        return decision

    def inspect(
        self, token: str | None, context: str | None, *, reconcile: bool = False, complete: bool = False,
    ) -> Decision:
        try:
            with request_budget():
                return self._inspect(token, context, complete=complete, reconcile=reconcile)
        except ConnectionError:
            raise DependencyUnavailable() from None

    def require_product(self, token: str | None, context: str | None) -> RegistrationState:
        """Future product routes must use this live guard, not a cached DTO."""
        decision = self.inspect(token, context)
        if decision.state.access_scope != "product":
            raise RegistrationError(RegistrationCode.PREPARATION_REQUIRED)
        return decision.state
