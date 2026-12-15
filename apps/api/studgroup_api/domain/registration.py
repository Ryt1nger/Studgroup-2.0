from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal
from unicodedata import category, normalize
from uuid import UUID


class RegistrationCode(StrEnum):
    INVALID_PROOF = "telegram_init_data_invalid"
    EXPIRED_PROOF = "telegram_init_data_expired"
    REPLAY = "telegram_init_data_replayed"
    INVALID_SESSION = "session_invalid"
    CONTEXT_MISMATCH = "session_context_mismatch"
    CONSENT_REQUIRED = "test_consent_required"
    ORIGIN_NOT_ALLOWED = "origin_not_allowed"
    TOO_LARGE = "request_too_large"
    UNSUPPORTED_MEDIA = "unsupported_media_type"
    VALIDATION = "validation_error"
    DISABLED = "registration_disabled"
    INSTITUTION_NOT_SUPPORTED = "institution_not_supported"
    GROUP_CODE_INVALID = "academic_group_code_invalid"
    STEP_CONFLICT = "registration_step_conflict"
    GROUP_UNAVAILABLE = "academic_group_unavailable"
    LK_REJECTED = "university_login_rejected"
    LK_ACTION = "university_action_required"
    LK_UNAVAILABLE = "university_login_unavailable"
    LK_CONSENT = "university_consent_required"
    LK_REVISION = "university_account_revision_conflict"
    LK_OPERATION = "operation_id_conflict"
    LK_ENCRYPTION = "credential_encryption_unavailable"
    PREPARATION_REQUIRED = "registration_preparation_required"


class RegistrationError(Exception):
    def __init__(self, code: RegistrationCode) -> None:
        self.code = code
        super().__init__(code.value)


TEST_CONSENT_VERSION = "identity-profile-test-v1"
PILOT_CONSENT_VERSION = "identity-profile-pilot-v1"
PROOF_MAX_AGE_SECONDS = 300
PROOF_FUTURE_TOLERANCE_SECONDS = 30
SESSION_LIFETIME_SECONDS = 86400
MAX_TELEGRAM_ID = (1 << 52) - 1


class RegistrationStep(StrEnum):
    DISPLAY_NAME = "display_name"
    ACADEMIC_GROUP = "academic_group"
    UNIVERSITY_ACCOUNT = "university_account"
    BOT_CONNECTION = "bot_connection"
    PREPARATION = "preparation"
    COMPLETED = "completed"


@dataclass(frozen=True)
class VerifiedProof:
    telegram_user_id: int
    digest: bytes
    auth_date: datetime
    valid_until: datetime


@dataclass(frozen=True)
class AcademicGroup:
    id: UUID
    institution_id: str
    group_code: str


@dataclass(frozen=True)
class AcademicGroupSelection:
    """Persisted selection, not membership or permission. Corrections advance its revision."""

    group: AcademicGroup
    version: int
    selected_at: datetime


@dataclass(frozen=True)
class RegistrationState:
    user_id: UUID
    registration_session_id: UUID
    display_name: str | None
    next_step: RegistrationStep
    session_expires_at: datetime
    academic_group: AcademicGroup | None = None
    registration_complete: bool = False
    access_scope: Literal["registration", "product"] = "registration"
    preparation_receipt: bool = False


def normalize_display_name(value: str) -> str:
    if not 1 <= len(value) <= 256:
        raise RegistrationError(RegistrationCode.VALIDATION)
    normalized = normalize("NFC", value)
    for i, char in enumerate(normalized):
        kind = category(char)
        if char in ("\u200c", "\u200d"):
            if (
                i == 0
                or i == len(normalized) - 1
                or category(normalized[i - 1])[0] not in "LMNS"
                or category(normalized[i + 1])[0] not in "LMNS"
            ):
                raise RegistrationError(RegistrationCode.VALIDATION)
        elif kind.startswith("C") or kind in ("Zl", "Zp"):
            raise RegistrationError(RegistrationCode.VALIDATION)
    spaced = "".join(" " if category(c) == "Zs" else c for c in normalized)
    result = " ".join(part for part in spaced.split(" ") if part)
    if not 1 <= len(result) <= 80 or not any(category(c)[0] in "LNS" for c in result):
        raise RegistrationError(RegistrationCode.VALIDATION)
    return result


@dataclass(frozen=True)
class AuthSession:
    id: UUID
    user_id: UUID
    token_digest: bytes
    proof_digest: bytes
    proof_valid_until: datetime
    scope: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
