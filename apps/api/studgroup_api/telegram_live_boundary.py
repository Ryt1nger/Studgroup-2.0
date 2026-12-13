"""Explicit composition seam for Agent 04. No public routes or deployment side effects."""
from collections.abc import Callable
from datetime import datetime
from typing import Literal
from uuid import UUID

from studgroup_api.adapters.telegram_bot_api import TelegramBotAPI
from studgroup_api.adapters.telegram_updates import TelegramUpdateHandler
from studgroup_api.application.telegram_connection import GroupStore, TelegramConnectionService
from studgroup_api.application.telegram_connection_budget import bounded, phase
from studgroup_api.domain.telegram_connection import (
    ConnectionCode,
    ConnectionError,
    Installation,
    Selection,
)
from studgroup_api.domain.telegram_live_prerequisites import (
    LiveEnrollmentSnapshot,
    authorization_revision,
)
from studgroup_api.storage.telegram_connection_ydb import YdbTelegramPersonalStore
from studgroup_api.storage.ydb import YdbStore
from studgroup_api.storage.ydb_repository import YdbRepository
from studgroup_api.telegram_connection_boundary import (
    GetGroupSelection,
    RequireActiveGroup,
    SyntheticConnectionBoundary,
    SyntheticEnrollment,
)

LiveEnrollmentProvider = Callable[[YdbRepository, UUID, UUID, int], LiveEnrollmentSnapshot]


@bounded
def saved_group_connection(
    groups: GroupStore, group_id: UUID,
) -> Literal["not_linked", "linked", "reconnect_required"]:
    """Server-only step-2 helper. Input is an already authorized catalog group.

    No chat identifier, member identity or live permission claim is returned.
    The final gate must still verify membership and current rights.
    """
    binding = phase(groups.binding, group_id)
    if binding is None:
        return "not_linked"
    return "linked" if binding.installation == Installation.ACTIVE else "reconnect_required"


class LiveConnectionBoundary(SyntheticConnectionBoundary):
    """Reuse the same transactions; a real LK provider is mandatory.

    Only compose against a dedicated test-bot database, never a synthetic or
    different bot's registration database. Agent 04 owns the shared gate.
    """

    def __init__(
        self, store: YdbStore, groups: GroupStore, telegram: TelegramBotAPI,
        require_active_group: RequireActiveGroup, get_group_selection: GetGroupSelection,
        clock: Callable[[], datetime], *, enrollment: LiveEnrollmentProvider,
        isolated_test_bot_approved: bool = False,
    ) -> None:
        if not isolated_test_bot_approved:
            raise ConnectionError(ConnectionCode.DEPENDENCY)
        telegram.require_ready()

        def validate(repo: YdbRepository, user: UUID, group: UUID, version: int) -> SyntheticEnrollment:
            # Convert validated real evidence to the already-existing internal
            # domain shape. The old synthetic provider returns the wrong type
            # and cannot authorize this boundary.
            snapshot = enrollment(repo, user, group, version)
            revision = authorization_revision(snapshot, user, group, version, clock())
            return SyntheticEnrollment(True, True, snapshot.installer_entitled, revision)

        super().__init__(
            store, groups, telegram, require_active_group, get_group_selection, clock,
            enrollment=validate, enabled=True, namespace=telegram.config.namespace,
        )
        self.live_api = telegram

    def _service(
        self, resolver: Callable[[YdbRepository, UUID], Selection],
    ) -> TelegramConnectionService:
        self.live_api.require_ready()
        return TelegramConnectionService(
            YdbTelegramPersonalStore(self.store, resolver, self._resolve_original),
            self.groups, self.live_api, self.clock,
            live_enabled=True, launch_url=self.live_api.launch_url, namespace=self.namespace,
        )

    def for_synthetic_events(self) -> TelegramConnectionService:
        raise ConnectionError(ConnectionCode.DEPENDENCY)

    def update_handler(self) -> TelegramUpdateHandler:
        return TelegramUpdateHandler(
            self.live_api.config, self._service(self._resolve_original), self.clock,
        )
