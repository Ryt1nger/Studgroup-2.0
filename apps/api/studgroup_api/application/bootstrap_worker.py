"""Priority initial-preparation worker. Sources are injected, not implemented here."""

from time import monotonic

from studgroup_api.adapters.admin_diagnostics import (
    Code,
    job_run,
    personal_run,
    public_run,
    publish,
)
from studgroup_api.adapters.owner_report import OwnerReports
from studgroup_api.application.lease_guard import lease_guard
from studgroup_api.domain.bootstrap import (
    MAX_ATTEMPTS,
    BootstrapAdapters,
    BootstrapFailure,
    personal_retry,
    validate_personal,
    validate_public,
)
from studgroup_api.storage.bootstrap_pg import PublicQueue
from studgroup_api.storage.bootstrap_ydb import PersonalQueue


class BootstrapWorker:
    def __init__(self, public: PublicQueue, personal: PersonalQueue, adapters: BootstrapAdapters,
                 reports: OwnerReports | None = None) -> None:
        self.public = public
        self.personal = personal
        self.adapters = adapters
        self.personal_first = True
        self.reports = reports

    def run_personal(self) -> bool:
        lease = self.personal.claim()
        if lease is None:
            return False
        run = personal_run(lease.task.user_id, lease.task.account_revision, lease.task.selection_version)
        started = monotonic()
        if not getattr(self.personal, "collection_ids", None):
            publish(Code.LK_JOB_STARTED, run=run, count=lease.attempts)
        publish(Code.PERSONAL_DATA_STARTED, run=run, count=lease.attempts)
        # The adapter is invoked only after the claim commit is confirmed.
        try:
            with job_run(run), lease_guard(lambda waiting: self.personal.renew(lease, waiting)):
                result = self.adapters.personal(lease.task)
            validate_personal(lease.task, result)
            publish(Code.PERSONAL_DATA_VALIDATED, run=run)
        except BootstrapFailure as exc:
            if self.personal.fail(lease, exc.code, exc.retryable):
                if exc.code in {"timeout", "captcha_expired"}:
                    publish(Code.JOB_TIMEOUT, run=run, count=lease.attempts)
                retry = personal_retry(exc.code, exc.retryable, lease.attempts)
                publish(
                    Code.PERSONAL_DATA_RETRY_WAIT if retry else Code.PERSONAL_DATA_FAILED,
                    run=run, count=lease.attempts, duration_ms=int((monotonic() - started) * 1000),
                    error_kind=exc.code,
                )
            else:
                publish(Code.PERSONAL_DATA_LEASE_LOST, run=run, count=lease.attempts)
        except Exception:
            if self.personal.fail(lease, "source_unavailable", True):
                retry = lease.attempts < MAX_ATTEMPTS
                publish(
                    Code.PERSONAL_DATA_RETRY_WAIT if retry else Code.PERSONAL_DATA_FAILED,
                    run=run, count=lease.attempts, duration_ms=int((monotonic() - started) * 1000),
                    error_kind="source_unavailable",
                )
            else:
                publish(Code.PERSONAL_DATA_LEASE_LOST, run=run, count=lease.attempts)
        else:
            # Unknown receipt commit propagates; do not mark failed or rerun
            # external work blindly. An expired lease is reclaimed by a worker.
            if self.personal.persisting(lease):
                publish(Code.PERSONAL_DATA_PERSISTING, run=run, count=lease.attempts)
                if self.personal.succeed(lease, result):
                    publish(
                        Code.PERSONAL_DATA_SAVED, run=run, count=lease.attempts,
                        duration_ms=int((monotonic() - started) * 1000),
                    )
                    if self.reports is not None:
                        self.reports.personal(lease.task, result)
                    return True
                publish(Code.PERSONAL_DATA_RESULT_NOT_SAVED, run=run, count=lease.attempts)
            else:
                publish(Code.PERSONAL_DATA_LEASE_LOST, run=run, count=lease.attempts)
        return True

    def run_public(self) -> bool:
        lease = self.public.claim()
        if lease is None:
            return False
        run = public_run(lease.task.group_id)
        started = monotonic()
        publish(Code.PUBLIC_SCHEDULE_STARTED, run=run, count=lease.attempts)
        try:
            with job_run(run), lease_guard(lambda waiting: self.public.renew(lease, waiting)):
                result = self.adapters.public(lease.task)
            validate_public(result, lease.task, require_payload=getattr(self.public, "require_payload", False) is True)
            publish(Code.PUBLIC_SCHEDULE_VALIDATED, run=run)
        except BootstrapFailure as exc:
            if self.public.fail(lease, exc.code, exc.retryable):
                if exc.code in {"timeout", "captcha_expired"}:
                    publish(Code.JOB_TIMEOUT, run=run, count=lease.attempts)
                retry = exc.retryable and lease.attempts < MAX_ATTEMPTS
                publish(
                    Code.PUBLIC_SCHEDULE_RETRY_WAIT if retry else Code.PUBLIC_SCHEDULE_FAILED,
                    run=run, count=lease.attempts, duration_ms=int((monotonic() - started) * 1000),
                    error_kind=exc.code,
                )
            else:
                publish(Code.PUBLIC_SCHEDULE_LEASE_LOST, run=run, count=lease.attempts)
        except Exception:
            if self.public.fail(lease, "source_unavailable", True):
                retry = lease.attempts < MAX_ATTEMPTS
                publish(
                    Code.PUBLIC_SCHEDULE_RETRY_WAIT if retry else Code.PUBLIC_SCHEDULE_FAILED,
                    run=run, count=lease.attempts, duration_ms=int((monotonic() - started) * 1000),
                    error_kind="source_unavailable",
                )
            else:
                publish(Code.PUBLIC_SCHEDULE_LEASE_LOST, run=run, count=lease.attempts)
        else:
            if self.public.persisting(lease):
                publish(Code.PUBLIC_SCHEDULE_PERSISTING, run=run, count=lease.attempts)
                if self.public.succeed(lease, result):
                    publish(
                        Code.PUBLIC_SCHEDULE_SAVED, run=run, count=lease.attempts,
                        duration_ms=int((monotonic() - started) * 1000),
                    )
                    if self.reports is not None:
                        self.reports.public(lease.task, result)
                    return True
                publish(Code.PUBLIC_SCHEDULE_RESULT_NOT_SAVED, run=run, count=lease.attempts)
            else:
                publish(Code.PUBLIC_SCHEDULE_LEASE_LOST, run=run, count=lease.attempts)
        return True

    def run_once(self) -> bool:
        # All registration jobs have priority 100. Alternate the two independent
        # stores so a busy shared queue cannot starve personal collection.
        first, second = (self.run_personal, self.run_public) if self.personal_first else (self.run_public, self.run_personal)
        self.personal_first = not self.personal_first
        return first() or second()
