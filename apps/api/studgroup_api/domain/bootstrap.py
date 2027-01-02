"""Source-neutral registration preparation contracts. All results are internal receipts."""

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from enum import StrEnum
from hashlib import sha256
from typing import Protocol
from uuid import UUID


class JobStatus(StrEnum):
    NOT_STARTED = "not_started"
    QUEUED = "queued"
    RUNNING = "running"
    RETRY_WAIT = "retry_wait"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class JobStage(StrEnum):
    WAITING = "waiting"
    COLLECTING = "collecting"
    PERSISTING = "persisting"
    DONE = "done"


MAX_ATTEMPTS = 5
LEASE_SECONDS = 120
PRIORITY = 100
RECEIPT = re.compile(r"[A-Za-z0-9._:-]{1,128}")
ERROR_CODES = frozenset({
    "lk_session_expired", "lk_session_missing", "lk_context_rejected",
    "adapter_unavailable", "source_unavailable", "source_rejected", "credentials_rejected",
    "timeout", "captcha_expired", "captcha_cancelled", "captcha_unavailable",
    "captcha_widget_unsupported", "captcha_capture_failed",
    "incomplete_collection", "group_mismatch", "invalid_result", "authorization_changed", "lease_expired",
})


@dataclass(frozen=True)
class JobView:
    status: JobStatus = JobStatus.NOT_STARTED
    stage: JobStage = JobStage.WAITING
    attempts: int = 0
    error_code: str | None = None


@dataclass(frozen=True)
class PublicTask:
    group_id: UUID
    institution_id: str
    group_code: str


@dataclass(frozen=True)
class PersonalTask:
    user_id: UUID
    group_id: UUID
    institution_id: str
    selection_version: int
    account_revision: int


@dataclass(frozen=True)
class PublicResult:
    data_revision: str
    payload: str = field(default="", repr=False)


@dataclass(frozen=True, repr=False)
class Collection:
    schedule: str
    attendance: str
    performance: str

    def revision(self) -> str:
        return sha256("\x00".join((self.schedule, self.attendance, self.performance)).encode()).hexdigest()


@dataclass(frozen=True, repr=False)
class RealEnrollment:
    """Internal evidence from the authenticated university source, not a UI assertion.

    The adapter must independently observe the academic group and account
    identity, then bind the observation to the exact authorized job generation.
    No raw account identifiers or personal source contents belong in this receipt.
    """

    user_id: UUID
    account_revision: int
    observed_group_code: str
    selection_version: int
    storage_event_id: UUID
    access_event_id: UUID
    observed_at: datetime


@dataclass(frozen=True)
class PersonalResult:
    data_revision: str
    verification_revision: str
    enrollment_revision: str
    confirmed_group_id: UUID
    individual_schedule: bool
    attendance: bool
    performance: bool
    real_enrollment: RealEnrollment | None = None
    collection: Collection | None = None


@dataclass(frozen=True)
class PublicLease:
    task: PublicTask
    token: UUID
    attempts: int


@dataclass(frozen=True)
class PersonalLease:
    task: PersonalTask
    token: UUID
    attempts: int


class BootstrapFailure(Exception):
    def __init__(self, code: str, *, retryable: bool = True) -> None:
        self.code = code if code in ERROR_CODES else "source_unavailable"
        self.retryable = retryable
        super().__init__(self.code)


class BootstrapAdapters(Protocol):
    def public(self, task: PublicTask) -> PublicResult: ...
    def personal(self, task: PersonalTask) -> PersonalResult: ...


class DisabledAdapters:
    """No fabricated receipts or external calls, including in the test runtime."""

    def public(self, task: PublicTask) -> PublicResult:
        raise BootstrapFailure("adapter_unavailable")

    def personal(self, task: PersonalTask) -> PersonalResult:
        raise BootstrapFailure("adapter_unavailable")


def validate_public(result: PublicResult, task: PublicTask | None = None, *, require_payload: bool = False) -> None:
    if not isinstance(result, PublicResult) or not isinstance(result.data_revision, str) or not RECEIPT.fullmatch(result.data_revision):
        raise BootstrapFailure("invalid_result", retryable=False)
    if not result.payload:
        if require_payload:
            raise BootstrapFailure("invalid_result", retryable=False)
        return  # synthetic queue tests are not admission to the real runtime
    try:
        if len(result.payload.encode()) > 1_000_000 or sha256(result.payload.encode()).hexdigest() != result.data_revision:
            raise ValueError
        data = json.loads(result.payload)
        if (not isinstance(data, dict) or set(data) not in ({"source", "group", "code", "confirmed", "period", "lessons"},
                    {"source", "group", "code", "confirmed", "period", "lessons", "empty_confirmed"})
                or data["source"] != "public" or data["confirmed"] is not True
                or not isinstance(data["code"], str) or not data["code"].strip()
                or (task is not None and data["code"] != task.group_code)):
            raise ValueError
        UUID(data["group"])
        if not isinstance(data["period"], list) or len(data["period"]) != 2:
            raise ValueError
        first, last = map(date.fromisoformat, data["period"])
        if ([first.isoformat(), last.isoformat()] != data["period"]
                or first > last or (last - first).days > 31 or not isinstance(data["lessons"], list)):
            raise ValueError
        if not data["lessons"] and (data.get("empty_confirmed") is not True or (last - first).days != 13):
            raise ValueError
        if data["lessons"] and "empty_confirmed" in data:
            raise ValueError
        allowed = {"day", "starts", "ends", "subject", "teacher", "room", "lesson_type", "stream_label",
                   "cancelled", "choice_generic", "has_alternatives", "personal_verified", "id", "sdo"}
        for lesson in data["lessons"]:
            if (not isinstance(lesson, dict) or not set(lesson) <= allowed
                    or lesson.get("personal_verified", False) is not False
                    or type(lesson["cancelled"]) is not bool
                    or not isinstance(lesson["subject"], str) or not lesson["subject"].strip()
                    or not first <= date.fromisoformat(lesson["day"]) <= last
                    or time.fromisoformat(lesson["starts"]) >= time.fromisoformat(lesson["ends"])):
                raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError, UnicodeError, RecursionError):
        raise BootstrapFailure("invalid_result", retryable=False) from None


def validate_personal(task: PersonalTask, result: PersonalResult) -> None:
    if (
        not isinstance(result, PersonalResult)
        or result.confirmed_group_id != task.group_id
        or any(flag is not True for flag in (
            result.individual_schedule, result.attendance, result.performance,
        ))
        or not all(isinstance(value, str) and RECEIPT.fullmatch(value) for value in (
            result.data_revision, result.verification_revision, result.enrollment_revision,
        ))
    ):
        raise BootstrapFailure("invalid_result", retryable=False)


SESSION_FAILURES = frozenset({"lk_session_expired", "lk_session_missing"})


def personal_retry(code: str, retryable: bool, attempts: int) -> bool:
    # The queue and the owner notification must agree on the final attempt.
    return retryable and attempts < MAX_ATTEMPTS and (code not in SESSION_FAILURES or attempts == 1)


def retry_delay(attempts: int) -> int:
    return min(300, 1 << min(attempts, 8))
