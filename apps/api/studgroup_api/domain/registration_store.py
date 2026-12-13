"""Storage-neutral transaction boundary for the registration application."""

from collections.abc import Callable
from datetime import datetime
from typing import Protocol, TypeVar
from uuid import UUID

from studgroup_api.domain.registration import (
    AcademicGroup,
    AcademicGroupSelection,
    AuthSession,
    RegistrationState,
)

T = TypeVar("T")


class RegistrationRepository(Protocol):
    def find_session(self, token_digest: bytes | None) -> AuthSession | None: ...
    def find_proof(self, digest: bytes) -> AuthSession | None: ...
    def get_or_create_identity(self, telegram_id: int, now: datetime) -> UUID: ...
    def add_session(self, auth: AuthSession) -> None: ...
    def state(self, auth: AuthSession) -> RegistrationState: ...
    def save_name(self, user_id: UUID, name: str, now: datetime) -> None: ...
    def get_group_selection(self, user_id: UUID) -> AcademicGroupSelection | None: ...
    def confirm_group_selection(
        self, user_id: UUID, group: AcademicGroup, now: datetime
    ) -> AcademicGroupSelection: ...
    def revoke_session(self, session_id: UUID, now: datetime) -> None: ...


class RegistrationStore(Protocol):
    def run_transaction(
        self, callback: Callable[[RegistrationRepository], T], *, deadline: float | None = None
    ) -> T: ...
