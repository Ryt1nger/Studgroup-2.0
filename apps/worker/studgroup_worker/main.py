import signal
from threading import Event
from types import FrameType

from studgroup_api.application.bootstrap_worker import BootstrapWorker
from studgroup_api.config import Settings
from studgroup_api.domain.bootstrap import BootstrapAdapters
from studgroup_api.observability import configure_logging, emit_event, emit_failure
from studgroup_api.storage.bootstrap_pg import PublicQueue
from studgroup_api.storage.bootstrap_ydb import PersonalQueue
from studgroup_api.storage.database import Database
from studgroup_api.storage.ydb import YdbStore


def run_worker(
    stop: Event, adapters: BootstrapAdapters | None = None, settings: Settings | None = None,
) -> None:
    configure_logging()
    emit_event("worker.started")
    try:
        # No source adapter is approved for the runtime yet. Do not consume
        # attempts or fabricate receipts while waiting for explicit injection.
        if stop.is_set():
            return
        if adapters is None:
            emit_event("worker.bootstrap_adapters_disabled")
            stop.wait()
            return
        resolved = settings or Settings()
        if resolved.environment != "test" or not resolved.registration_test_enabled:
            emit_event("worker.bootstrap_gate_closed")
            return
        database = Database(resolved)
        try:
            store = YdbStore(resolved)
            try:
                worker = BootstrapWorker(PublicQueue(database), PersonalQueue(store), adapters)
                while not stop.is_set():
                    try:
                        if not worker.run_once():
                            stop.wait(0.5)
                    except Exception as exc:
                        emit_failure("worker.bootstrap_dependency", exc)
                        stop.wait(1)
            finally:
                store.close()
        finally:
            database.close()
    finally:
        emit_event("worker.stopped")


def main() -> None:
    stop = Event()

    def request_stop(signum: int, frame: FrameType | None) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    run_worker(stop)


if __name__ == "__main__":
    main()
