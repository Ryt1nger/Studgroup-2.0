"""Storage-neutral transaction boundary for the registration application."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Protocol, TypeVar
from uuid import UUID

from studgroup_api.domain.registration import (
    AcademicGroup,
    AcademicGroupSelection,
    AuthSession,
    RegistrationState,
)
from studgroup_api.domain.university_account import AccountState, AuthorizedContext, Operation

if TYPE_CHECKING:
    from studgroup_api.adapters.university_account_crypto import Envelope
    from studgroup_api.application.university_account import Mutation

T = TypeVar("T")


@dataclass(frozen=True, repr=False)
class SelectionRebind:
    context: AuthorizedContext
    revision: int
    original: "Envelope"
    replacement: "Envelope"


class RegistrationRepository(Protocol):
    def find_session(self, token_digest: bytes | None) -> AuthSession | None: ...
    def find_proof(self, digest: bytes) -> AuthSession | None: ...
    def get_or_create_identity(self, telegram_id: int, now: datetime) -> UUID: ...
    def identity_telegram_id(self, user_id: UUID) -> int: ...
    def add_session(self, auth: AuthSession) -> None: ...
    def state(self, auth: AuthSession) -> RegistrationState: ...
    def save_name(self, user_id: UUID, name: str, now: datetime) -> None: ...
    def get_group_selection(self, user_id: UUID) -> AcademicGroupSelection | None: ...
    def confirm_group_selection(
        self, user_id: UUID, group: AcademicGroup, now: datetime
    ) -> AcademicGroupSelection: ...
    def replace_group_selection(
        self, auth: AuthSession, expected: AcademicGroupSelection, group: AcademicGroup, now: datetime,
        rebind: SelectionRebind | None = None,
    ) -> AcademicGroupSelection: ...
    def university_account_state(self, user_id: UUID, institution_id: str) -> AccountState: ...
    def university_account_envelope(
        self, context: AuthorizedContext, expected_revision: int,
    ) -> "Envelope": ...
    def university_account_operation(self, user_id: UUID, operation_id: UUID) -> Operation | None: ...
    def apply_university_account(self, context: AuthorizedContext, mutation: "Mutation") -> None: ...
    def revoke_session(self, session_id: UUID, now: datetime) -> None: ...


class RegistrationStore(Protocol):
    def run_transaction(
        self, callback: Callable[[RegistrationRepository], T], *, deadline: float | None = None
    ) -> T: ...
