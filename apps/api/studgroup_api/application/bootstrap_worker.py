"""Priority initial-preparation worker. Sources are injected, not implemented here."""

from time import monotonic
from uuid import uuid4

from studgroup_api.adapters.admin_diagnostics import Code, job_run, publish
from studgroup_api.domain.bootstrap import (
    MAX_ATTEMPTS,
    BootstrapAdapters,
    BootstrapFailure,
    validate_personal,
    validate_public,
)
from studgroup_api.storage.bootstrap_pg import PublicQueue
from studgroup_api.storage.bootstrap_ydb import PersonalQueue


class BootstrapWorker:
    def __init__(self, public: PublicQueue, personal: PersonalQueue, adapters: BootstrapAdapters) -> None:
        self.public = public
        self.personal = personal
        self.adapters = adapters
        self.personal_first = True

    def _personal(self) -> bool:
        lease = self.personal.claim()
        if lease is None:
            return False
        run = uuid4()
        started = monotonic()
        publish(Code.LK_JOB_STARTED, run=run, count=lease.attempts)
        publish(Code.PERSONAL_DATA_STARTED, run=run, count=lease.attempts)
        # The adapter is invoked only after the claim commit is confirmed.
        try:
            with job_run(run):
                result = self.adapters.personal(lease.task)
            validate_personal(lease.task, result)
            publish(Code.PERSONAL_DATA_VALIDATED, run=run)
        except BootstrapFailure as exc:
            if self.personal.fail(lease, exc.code, exc.retryable):
                retry = exc.retryable and lease.attempts < MAX_ATTEMPTS
                publish(
                    Code.PERSONAL_DATA_RETRY_WAIT if retry else Code.PERSONAL_DATA_FAILED,
                    run=run, count=lease.attempts, duration_ms=int((monotonic() - started) * 1000),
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
                    return True
                publish(Code.PERSONAL_DATA_RESULT_NOT_SAVED, run=run, count=lease.attempts)
            else:
                publish(Code.PERSONAL_DATA_LEASE_LOST, run=run, count=lease.attempts)
        return True

    def _public(self) -> bool:
        lease = self.public.claim()
        if lease is None:
            return False
        run = uuid4()
        started = monotonic()
        publish(Code.PUBLIC_SCHEDULE_STARTED, run=run, count=lease.attempts)
        try:
            with job_run(run):
                result = self.adapters.public(lease.task)
            validate_public(result)
            publish(Code.PUBLIC_SCHEDULE_VALIDATED, run=run)
        except BootstrapFailure as exc:
            if self.public.fail(lease, exc.code, exc.retryable):
                retry = exc.retryable and lease.attempts < MAX_ATTEMPTS
                publish(
                    Code.PUBLIC_SCHEDULE_RETRY_WAIT if retry else Code.PUBLIC_SCHEDULE_FAILED,
                    run=run, count=lease.attempts, duration_ms=int((monotonic() - started) * 1000),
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
                    return True
                publish(Code.PUBLIC_SCHEDULE_RESULT_NOT_SAVED, run=run, count=lease.attempts)
            else:
                publish(Code.PUBLIC_SCHEDULE_LEASE_LOST, run=run, count=lease.attempts)
        return True

    def run_once(self) -> bool:
        # All registration jobs have priority 100. Alternate the two independent
        # stores so a busy shared queue cannot starve personal collection.
        first, second = (self._personal, self._public) if self.personal_first else (self._public, self._personal)
        self.personal_first = not self.personal_first
        return first() or second()
