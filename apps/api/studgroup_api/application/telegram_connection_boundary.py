"""Integration seam for Agent 04's published active-group contract.

No public enrollment or fixture endpoint. The only enrollment provider allowed
in this slice is an explicitly injected synthetic assertion, denied by default.
"""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from studgroup_api.application.telegram_connection import (
    GroupStore,
    TelegramConnectionService,
    TelegramPort,
    require,
)
from studgroup_api.domain.registration import AuthSession
from studgroup_api.domain.registration_store import RegistrationRepository
from studgroup_api.domain.telegram_connection import ConnectionCode, Selection
from studgroup_api.storage.telegram_connection_ydb import (
    YdbTelegramPersonalStore,
    validated_native,
)
from studgroup_api.storage.ydb import YdbStore
from studgroup_api.storage.ydb_repository import YdbRepository, telegram_id


class GroupReference(Protocol):
    @property
    def id(self) -> UUID: ...


class GroupSelection(Protocol):
    @property
    def group(self) -> GroupReference: ...
    @property
    def version(self) -> int: ...


# Exactly Agent 04's require_active_group(repo, token, context) contract,
# typed structurally to compile on the pinned base before PR #14 is integrated.
RequireActiveGroup = Callable[
    [RegistrationRepository, str | None, str | None], tuple[AuthSession, GroupSelection]
]
GetGroupSelection = Callable[[YdbRepository, UUID], GroupSelection | None]


@dataclass(frozen=True)
class SyntheticEnrollment:
    enrollment_verified: bool
    prerequisite_verified: bool
    installer_entitled: bool


EnrollmentProvider = Callable[[YdbRepository, UUID, UUID, int], SyntheticEnrollment]


def deny_enrollment(
    repo: YdbRepository, user_id: UUID, group_id: UUID, version: int,
) -> SyntheticEnrollment:
    return SyntheticEnrollment(False, False, False)


class SyntheticConnectionBoundary:
    def __init__(
        self, store: YdbStore, groups: GroupStore, telegram: TelegramPort,
        require_active_group: RequireActiveGroup, get_group_selection: GetGroupSelection,
        clock: Callable[[], datetime], *, enrollment: EnrollmentProvider = deny_enrollment,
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
        self, repo: YdbRepository, auth: AuthSession, group: GroupSelection,
    ) -> Selection:
        require(self.enabled, ConnectionCode.DEPENDENCY)
        require(auth.scope == "registration" and auth.revoked_at is None
                and self.clock() < auth.expires_at, ConnectionCode.SESSION)
        user, _ = repo.identity(auth.user_id)
        proof = self.enrollment(repo, auth.user_id, group.group.id, group.version)
        return Selection(
            auth.user_id, auth.id, telegram_id(user["telegram_user_id"]), group.group.id,
            group.version, auth.expires_at, proof.enrollment_verified,
            proof.installer_entitled, proof.prerequisite_verified,
        )

    def _service(
        self, resolver: Callable[[YdbRepository, UUID], Selection],
    ) -> TelegramConnectionService:
        return TelegramConnectionService(
            YdbTelegramPersonalStore(self.store, resolver), self.groups, self.telegram,
            self.clock, synthetic_enabled=self.enabled, namespace=self.namespace,
            token_factory=self.token_factory,
        )

    def for_request(
        self, token: str | None, context: str | None,
    ) -> tuple[TelegramConnectionService, UUID]:
        require(self.enabled, ConnectionCode.DEPENDENCY)
        def resolve(repo: YdbRepository) -> Selection:
            auth, group = self.require_active_group(repo, token, context)
            return self._selection(repo, auth, group)
        # Never use the public context UUID as a bearer credential. Revalidate
        # the original cookie+context inside every dependent YDB transaction.
        selection = validated_native(self.store, resolve)
        def bound(repo: YdbRepository, session_id: UUID) -> Selection:
            current = resolve(repo)
            require(current.session_id == session_id == selection.session_id, ConnectionCode.CONTEXT)
            return current
        return self._service(bound), selection.session_id

    def for_synthetic_events(self) -> TelegramConnectionService:
        require(self.enabled, ConnectionCode.DEPENDENCY)
        # Internal-only: the event path derives session_id from a stored attempt,
        # not a request DTO. No HTTP router invokes this resolver.
        def resolve(repo: YdbRepository, session_id: UUID) -> Selection:
            auth = repo.auth(session_id)
            group = self.get_group_selection(repo, auth.user_id)
            if group is None:
                require(False, ConnectionCode.GROUP_REQUIRED)
                raise AssertionError("unreachable")
            return self._selection(repo, auth, group)
        return self._service(resolve)
