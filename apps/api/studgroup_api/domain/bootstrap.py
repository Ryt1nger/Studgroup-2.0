"""Source-neutral registration preparation contracts. All results are internal receipts."""

import re
from dataclasses import dataclass, field
from datetime import datetime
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
    "adapter_unavailable", "source_unavailable", "source_rejected",
    "timeout", "captcha_expired", "captcha_cancelled", "captcha_unavailable",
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


def validate_public(result: PublicResult) -> None:
    if isinstance(result, PublicResult) and result.payload and (
        len(result.payload.encode()) > 1_000_000
        or sha256(result.payload.encode()).hexdigest() != result.data_revision
    ):
        raise BootstrapFailure("invalid_result", retryable=False)
    if not isinstance(result, PublicResult) or not isinstance(result.data_revision, str) or not RECEIPT.fullmatch(result.data_revision):
        raise BootstrapFailure("invalid_result", retryable=False)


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


def retry_delay(attempts: int) -> int:
    return min(300, 1 << min(attempts, 8))
