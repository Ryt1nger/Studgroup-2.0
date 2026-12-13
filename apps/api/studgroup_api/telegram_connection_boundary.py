"""Integration seam for Agent 04's published active-group contract.

No public enrollment or fixture endpoint. The only enrollment provider allowed
in this slice is an explicitly injected synthetic assertion, denied by default.
"""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from uuid import UUID

from studgroup_api.application.telegram_connection import (
    GroupStore,
    TelegramConnectionService,
    TelegramPort,
    require,
)
from studgroup_api.domain.registration import (
    AcademicGroupSelection,
    AuthSession,
    RegistrationCode,
    RegistrationError,
)
from studgroup_api.domain.registration_store import RegistrationRepository
from studgroup_api.domain.telegram_connection import (
    ConnectionCode,
    ConnectionError,
    Selection,
)
from studgroup_api.domain.university_account import ConsentStatus, view
from studgroup_api.storage.telegram_connection_ydb import (
    YdbTelegramPersonalStore,
    validated_native,
)
from studgroup_api.storage.ydb import YdbStore
from studgroup_api.storage.ydb_repository import YdbRepository, telegram_id


RequireActiveGroup = Callable[
    [RegistrationRepository, str | None, str | None], tuple[AuthSession, AcademicGroupSelection]
]
GetGroupSelection = Callable[[YdbRepository, UUID], AcademicGroupSelection | None]


@dataclass(frozen=True)
class SyntheticEnrollment:
    enrollment_verified: bool
    prerequisite_verified: bool
    installer_entitled: bool
    # Hash of canonical non-secret versions covering enrollment, account and both consents.
    # Must change on revoke/regrant or replacement, not merely when boolean values change.
    authorization_revision: str


EnrollmentProvider = Callable[[YdbRepository, UUID, UUID, int], SyntheticEnrollment]


def deny_enrollment(
    repo: YdbRepository, user_id: UUID, group_id: UUID, version: int,
) -> SyntheticEnrollment:
    return SyntheticEnrollment(False, False, False, "")


def current_prerequisites(
    repo: YdbRepository, user_id: UUID, group_id: UUID, version: int,
) -> SyntheticEnrollment:
    """Read trusted test-only evidence tied to exact current account/consent versions."""
    account = repo.university_account_state(user_id, "ranepa")
    account_view = view(account)
    require(account_view.storage_consent_status == ConsentStatus.ACCEPTED
            and account_view.access_consent_status == ConsentStatus.ACCEPTED,
            ConnectionCode.CONSENTS_REQUIRED)
    require(account.saved, ConnectionCode.LK_REQUIRED)
    rows = repo.select("telegram_synthetic_prerequisites", {
        "user_id": str(user_id), "group_id": str(group_id),
    })
    require(len(rows) <= 1, ConnectionCode.DEPENDENCY)
    if not rows:
        raise ConnectionError(ConnectionCode.LK_REQUIRED)
    proof = rows[0]
    require(proof["account_revision"] == account.revision
            and bool(proof["verification_revision"]), ConnectionCode.LK_REQUIRED)
    require(proof["selection_revision"] == version
            and bool(proof["enrollment_revision"]), ConnectionCode.ENROLLMENT_REQUIRED)
    storage, access = account.storage.acceptance, account.access.acceptance
    if storage is None or access is None:
        raise ConnectionError(ConnectionCode.CONSENTS_REQUIRED)
    # No credentials, ciphertext, cookies or secret identifiers in this digest.
    revision = sha256("|".join((str(account.revision), str(version),
        str(storage.event_id), storage.version, storage.document_sha256,
        str(access.event_id), access.version, access.document_sha256,
        str(proof["verification_revision"]), str(proof["enrollment_revision"]),
    )).encode()).hexdigest()
    entitlement = proof["installer_entitled"]
    require(type(entitlement) is bool, ConnectionCode.DEPENDENCY)
    return SyntheticEnrollment(True, True, entitlement is True, revision)


class SyntheticConnectionBoundary:
    def __init__(
        self, store: YdbStore, groups: GroupStore, telegram: TelegramPort,
        require_active_group: RequireActiveGroup, get_group_selection: GetGroupSelection,
        clock: Callable[[], datetime], *, enrollment: EnrollmentProvider = current_prerequisites,
        enabled: bool = False, namespace: str = "synthetic",
        token_factory: Callable[[], str] | None = None,
    ) -> None:
        self.store = store
        self.groups = groups
        self.telegram = telegram
        self.require_active_group = require_active_group
        self.get_group_selection = get_group_selection
        self.clock = clock
        self.enrollment = enrollment
        self.enabled = enabled
        self.namespace = namespace
        self.token_factory = token_factory

    def _selection(
        self, repo: YdbRepository, auth: AuthSession, group: AcademicGroupSelection,
    ) -> Selection:
        require(self.enabled, ConnectionCode.DEPENDENCY)
        require(auth.scope == "registration" and auth.revoked_at is None
                and self.clock() < auth.expires_at, ConnectionCode.SESSION)
        require(group.group.institution_id == "ranepa", ConnectionCode.GROUP_REQUIRED)
        user, _ = repo.identity(auth.user_id)
        proof = self.enrollment(repo, auth.user_id, group.group.id, group.version)
        return Selection(
            auth.user_id, auth.id, telegram_id(user["telegram_user_id"]), group.group.id,
            group.version, auth.expires_at, proof.enrollment_verified,
            proof.installer_entitled, proof.prerequisite_verified, proof.authorization_revision,
        )

    def _service(
        self, resolver: Callable[[YdbRepository, UUID], Selection],
    ) -> TelegramConnectionService:
        return TelegramConnectionService(
            YdbTelegramPersonalStore(self.store, resolver, self._resolve_original),
            self.groups, self.telegram,
            self.clock, synthetic_enabled=self.enabled, namespace=self.namespace,
            token_factory=self.token_factory,
        )

    def for_request(
        self, token: str | None, context: str | None,
    ) -> tuple[TelegramConnectionService, UUID]:
        require(self.enabled, ConnectionCode.DEPENDENCY)
        def resolve(repo: YdbRepository) -> Selection:
            try:
                auth, group = self.require_active_group(repo, token, context)
            except RegistrationError as exc:
                if exc.code == RegistrationCode.STEP_CONFLICT:
                    raise ConnectionError(ConnectionCode.GROUP_REQUIRED) from None
                raise
            return self._selection(repo, auth, group)
        # Never use the public context UUID as a bearer credential. Revalidate
        # the original cookie+context inside every dependent YDB transaction.
        selection = validated_native(self.store, resolve)
        def bound(repo: YdbRepository, session_id: UUID) -> Selection:
            current = resolve(repo)
            require(current.session_id == session_id == selection.session_id, ConnectionCode.CONTEXT)
            return current
        return self._service(bound), selection.session_id

    def _resolve_original(self, repo: YdbRepository, session_id: UUID) -> Selection:
        # Internal-only: the session ID comes from a persisted attempt, never
        # from a public context header as a credential. Reuse shared auth/selection.
        if repo.one("auth_sessions", str(session_id)) is None:
            raise ConnectionError(ConnectionCode.SESSION)
        auth = repo.auth(session_id)
        require(auth.scope == "registration" and auth.revoked_at is None
                and self.clock() < auth.expires_at, ConnectionCode.SESSION)
        group = self.get_group_selection(repo, auth.user_id)
        if group is None:
            raise ConnectionError(ConnectionCode.GROUP_REQUIRED)
        return self._selection(repo, auth, group)

    def for_synthetic_events(self) -> TelegramConnectionService:
        require(self.enabled, ConnectionCode.DEPENDENCY)
        return self._service(self._resolve_original)
