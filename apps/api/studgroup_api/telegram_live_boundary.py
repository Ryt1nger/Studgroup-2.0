"""Explicit composition seam for Agent 04. No public routes or deployment side effects."""
from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from studgroup_api.adapters.telegram_bot_api import TelegramBotAPI
from studgroup_api.adapters.telegram_updates import TelegramUpdateHandler
from studgroup_api.application.telegram_connection import GroupStore, TelegramConnectionService
from studgroup_api.domain.telegram_connection import ConnectionCode, ConnectionError, Selection
from studgroup_api.storage.telegram_connection_ydb import YdbTelegramPersonalStore
from studgroup_api.storage.ydb import YdbStore
from studgroup_api.storage.ydb_repository import YdbRepository
from studgroup_api.telegram_connection_boundary import (
    EnrollmentProvider,
    GetGroupSelection,
    RequireActiveGroup,
    SyntheticConnectionBoundary,
    current_prerequisites,
    deny_enrollment,
)


class LiveConnectionBoundary(SyntheticConnectionBoundary):
    """Reuse the same transactions; a real LK provider is mandatory.

    Only compose against a dedicated test-bot database, never a synthetic or
    different bot's registration database. Agent 04 owns the shared gate.
    """

    def __init__(
        self, store: YdbStore, groups: GroupStore, telegram: TelegramBotAPI,
        require_active_group: RequireActiveGroup, get_group_selection: GetGroupSelection,
        clock: Callable[[], datetime], *, enrollment: EnrollmentProvider,
        isolated_test_bot_approved: bool = False,
    ) -> None:
        if not isolated_test_bot_approved or enrollment in (current_prerequisites, deny_enrollment):
            raise ConnectionError(ConnectionCode.DEPENDENCY)
        telegram.require_ready()
        super().__init__(
            store, groups, telegram, require_active_group, get_group_selection, clock,
            enrollment=enrollment, enabled=True, namespace=telegram.config.namespace,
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
