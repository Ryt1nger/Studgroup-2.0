"""Priority initial-preparation worker. Sources are injected, not implemented here."""

from uuid import uuid4

from studgroup_api.adapters.admin_diagnostics import Code, publish
from studgroup_api.domain.bootstrap import (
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
        publish(Code.LK_JOB_STARTED, run=run)
        publish(Code.PERSONAL_DATA_STARTED, run=run)
        # The adapter is invoked only after the claim commit is confirmed.
        try:
            result = self.adapters.personal(lease.task)
            validate_personal(lease.task, result)
            publish(Code.PERSONAL_DATA_VALIDATED, run=run)
        except BootstrapFailure as exc:
            self.personal.fail(lease, exc.code, exc.retryable)
            publish(Code.PERSONAL_DATA_FAILED, run=run)
        except Exception:
            self.personal.fail(lease, "source_unavailable", True)
            publish(Code.PERSONAL_DATA_FAILED, run=run, error_kind="source_unavailable")
        else:
            # Unknown receipt commit propagates; do not mark failed or rerun
            # external work blindly. An expired lease is reclaimed by a worker.
            if self.personal.persisting(lease):
                self.personal.succeed(lease, result)
                publish(Code.PERSONAL_DATA_SAVED, run=run)
        return True

    def _public(self) -> bool:
        lease = self.public.claim()
        if lease is None:
            return False
        run = uuid4()
        publish(Code.PUBLIC_SCHEDULE_STARTED, run=run)
        try:
            result = self.adapters.public(lease.task)
            validate_public(result)
            publish(Code.PUBLIC_SCHEDULE_VALIDATED, run=run)
        except BootstrapFailure as exc:
            self.public.fail(lease, exc.code, exc.retryable)
            publish(Code.PUBLIC_SCHEDULE_FAILED, run=run)
        except Exception:
            self.public.fail(lease, "source_unavailable", True)
            publish(Code.PUBLIC_SCHEDULE_FAILED, run=run, error_kind="source_unavailable")
        else:
            if self.public.persisting(lease):
                self.public.succeed(lease, result)
                publish(Code.PUBLIC_SCHEDULE_SAVED, run=run)
        return True

    def run_once(self) -> bool:
        # All registration jobs have priority 100. Alternate the two independent
        # stores so a busy shared queue cannot starve personal collection.
        first, second = (self._personal, self._public) if self.personal_first else (self._public, self._personal)
        self.personal_first = not self.personal_first
        return first() or second()
