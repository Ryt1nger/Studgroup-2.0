"""Isolated Telegram connection domain; no transport or database dependencies."""
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class ConnectionCode(StrEnum):
    GROUP_REQUIRED = "telegram_group_required"
    LK_REQUIRED = "telegram_lk_verification_required"
    ENROLLMENT_REQUIRED = "telegram_enrollment_required"
    CONSENTS_REQUIRED = "telegram_consents_required"
    OBSERVATION_STALE = "telegram_observation_stale"
    WAITING = "telegram_waiting_for_installer"
    NOT_ENTITLED = "telegram_connection_not_entitled"
    ALREADY_LINKED = "telegram_connection_already_linked"
    PENDING = "telegram_connection_pending"
    EXPIRED = "telegram_connection_expired"
    CANDIDATE_INVALID = "telegram_candidate_invalid"
    CHAT_CONFLICT = "telegram_chat_conflict"
    BOT_MISSING = "telegram_bot_missing"
    RIGHTS = "telegram_bot_permissions_insufficient"
    NOT_MEMBER = "telegram_membership_not_confirmed"
    NOT_ADMIN = "telegram_installer_not_admin"
    LOST = "telegram_connection_lost"
    DEPENDENCY = "dependency_unavailable"
    SESSION = "session_invalid"
    CONTEXT = "session_context_mismatch"


class ConnectionError(Exception):
    def __init__(self, code: ConnectionCode) -> None:
        self.code = code
        super().__init__(code.value)


class AttemptPhase(StrEnum):
    ISSUED = "issued"
    CANDIDATE = "candidate"
    PENDING = "pending"
    DONE = "done"
    CANCELLED = "cancelled"
    FAILED = "failed"


class Installation(StrEnum):
    ACTIVE = "active"
    REMOVED = "removed"
    INSUFFICIENT = "insufficient_permissions"
    LOST = "connection_lost"


@dataclass(frozen=True)
class Selection:
    """Trusted internal result, never constructed from a public DTO."""

    user_id: UUID
    session_id: UUID
    telegram_user_id: int
    group_id: UUID
    revision: int
    session_expires_at: datetime
    enrollment_verified: bool
    installer_entitled: bool
    prerequisite_verified: bool
    authorization_revision: str


@dataclass(frozen=True)
class Attempt:
    id: UUID
    user_id: UUID
    session_id: UUID
    group_id: UUID
    selection_revision: int
    authorization_revision: str
    namespace: str
    digest: bytes
    expires_at: datetime
    phase: AttemptPhase = AttemptPhase.ISSUED
    candidate_id: UUID | None = None
    chat_id: int | None = None
    label: str | None = None
    operation_id: UUID | None = None
    epoch: int | None = None
    observed_at: datetime | None = None


@dataclass(frozen=True)
class Binding:
    group_id: UUID
    chat_id: int
    operation_id: UUID
    revision: int
    epoch: int
    installation: Installation


@dataclass(frozen=True)
class Evidence:
    user_id: UUID
    group_id: UUID
    selection_revision: int
    binding_revision: int
    epoch: int
    authorization_revision: str
    checked_at: datetime
    expires_at: datetime
    permissions_policy_version: str = "telegram-registration-v1"
    member_epoch: int = 0


@dataclass(frozen=True)
class Member:
    status: str
    is_member: bool = False
    can_manage_chat: bool = False

    @property
    def known(self) -> bool:
        return self.status in {"creator", "administrator", "member", "restricted", "left", "kicked"}

    @property
    def present(self) -> bool:
        return self.status in {"creator", "administrator", "member"} or (
            self.status == "restricted" and self.is_member
        )

    @property
    def administrator(self) -> bool:
        return self.status in {"creator", "administrator"}

    @property
    def bot_ready(self) -> bool:
        return self.status == "administrator" and self.can_manage_chat


@dataclass(frozen=True)
class StartEvent:
    """Normalized trusted synthetic input, not a public request body."""

    namespace: str
    update_id: int
    token: str = field(repr=False)
    actor_id: int
    chat_id: int
    chat_type: str
    label: str | None = None
    anonymous: bool = False
    forwarded: bool = False
    actor_is_bot: bool = False


@dataclass(frozen=True)
class ChangeEvent:
    namespace: str
    update_id: int
    chat_id: int
    bot_changed: bool
    departed_telegram_id: int | None = None


@dataclass(frozen=True)
class StartReceipt:
    attempt_id: UUID
    chat_id: int


@dataclass(frozen=True)
class EventReceipt:
    operation_id: UUID
    chat_id: int
    bot_changed: bool
    applied: bool = False
    departed_telegram_id: int | None = None


@dataclass(frozen=True)
class PendingChange:
    chat_id: int
    operation_id: UUID
    installation: Installation | None


@dataclass(frozen=True)
class ConnectionView:
    group_id: UUID
    mode: str
    status: str
    candidate_id: UUID | None = None
    label: str | None = None
    attempt_expires_at: datetime | None = None
    verified_at: datetime | None = None
    action: str = "none"


@dataclass(frozen=True)
class Issued:
    connection: ConnectionView
    expires_at: datetime
    launch_url: str | None = field(default=None, repr=False)
