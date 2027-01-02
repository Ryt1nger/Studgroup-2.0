"""One controlled worker process with independent, bounded queues."""
import signal
from collections.abc import Callable
from multiprocessing.connection import Connection
from threading import Event, Lock, Thread
from time import monotonic
from types import FrameType

from studgroup_api.adapters.admin_diagnostics import Config, flush
from studgroup_api.adapters.owner_report import OwnerReports
from studgroup_api.adapters.ranepa_collection import RanepaAdapters
from studgroup_api.adapters.university_account_crypto import ClientKeyProvider, EnvelopeCipher
from studgroup_api.application.bootstrap_worker import BootstrapWorker
from studgroup_api.application.lk_worker import LoginWorker, authorize
from studgroup_api.config import Settings
from studgroup_api.domain.bootstrap import BootstrapAdapters
from studgroup_api.domain.health import DependencyUnavailable
from studgroup_api.manual.ranepa_manual_captcha import ManualBridge
from studgroup_api.observability import configure_logging, emit_event, emit_failure
from studgroup_api.storage.bootstrap_pg import PublicQueue
from studgroup_api.storage.bootstrap_ydb import PersonalQueue, pilot_public_groups, validated
from studgroup_api.storage.database import Database
from studgroup_api.storage.ydb import YdbStore


class FailureThrottle:
    def __init__(self) -> None:
        self.lock = Lock()
        self.next_notice = 0.0

    def failure(self, exc: Exception) -> None:
        with self.lock:
            now = monotonic()
            if now >= self.next_notice:
                self.next_notice = now + 120.0
                emit_failure("worker.bootstrap_dependency", exc)


def consume(stop: Event, step: Callable[[], bool], throttle: FailureThrottle, delay: float = 0) -> None:
    if stop.wait(delay):
        return
    failures = 0
    while not stop.is_set():
        try:
            worked = step()
            failures = 0
            # Even completed jobs leave a pause before another database claim.
            stop.wait(2 if worked else 8)
        except Exception as exc:
            failures += 1
            throttle.failure(exc)
            stop.wait(min(60, 5 * 2 ** min(failures - 1, 4)))


def verify_dependencies(database: Database, store: YdbStore, stop: Event) -> None:
    # A new spawned process must establish its own IAM token, driver and sessions.
    # Keep ordinary request budgets unchanged; still verify the complete schema and ledger.
    for attempt in range(3):
        if stop.is_set():
            raise DependencyUnavailable()
        try:
            database.check()
            store.check(budget=18.0)
            return
        except DependencyUnavailable:
            if attempt == 2:
                raise
            emit_event("worker.startup_dependency_retry")
            stop.wait(2)


def run_worker(
    stop: Event, adapters: BootstrapAdapters | None = None, settings: Settings | None = None,
    pipe: Connection | None = None,
) -> None:
    configure_logging()
    if stop.is_set():
        return
    # The standalone Compose worker has no credentials, DB URL or owner IPC.
    # Only the supervised child can receive a real manual challenge.
    if adapters is None and pipe is None:
        emit_event("worker.bootstrap_adapters_disabled")
        stop.wait()
        return
    resolved = settings or Settings()
    if adapters is not None and (resolved.environment != "test" or not resolved.registration_test_enabled):
        raise RuntimeError("Injected sources require the isolated test configuration")
    database = Database(resolved)
    try:
        store = YdbStore(resolved, worker=adapters is None)
        try:
            if adapters is None:
                keyring = resolved.staging_client_keyring
                diagnostic = Config.from_env()
                if (not resolved.staging_lk_worker_enabled or not resolved.staging_client
                        or resolved.environment != "staging" or not keyring
                        or not resolved.staging_identity_enabled or pipe is None or diagnostic is None):
                    raise RuntimeError("Closed pilot dependency unavailable")
                verify_dependencies(database, store, stop)
                bridge = ManualBridge()
                bridge.serve(pipe, stop)
                cipher = EnvelopeCipher(ClientKeyProvider(keyring.get_secret_value(), environment="staging"))
                allowed = resolved.pilot_telegram_ids()
                login = LoginWorker(PersonalQueue(store), cipher, allowed, bridge)
                consumers = [(f"lk-{i}", login.run_once) for i in range(min(2, len(allowed)))]
                if resolved.staging_collection_enabled:
                    reports = None
                    if resolved.staging_owner_data_reports:
                        if allowed != frozenset({diagnostic.admin_id}):
                            raise RuntimeError("Owner report recipient not authorized")
                        reports = OwnerReports(diagnostic,
                            public_allowed=lambda task: task.group_id in pilot_public_groups(store, allowed),
                            personal_allowed=lambda task: bool(validated(store, lambda repo: authorize(repo, task, allowed))))
                    collector = BootstrapWorker(PublicQueue(database,
                        allowed_groups=lambda: pilot_public_groups(store, allowed), require_payload=True),
                        PersonalQueue(store, collection_ids=allowed, cipher=cipher),
                        RanepaAdapters(store,cipher,allowed,bridge), reports=reports)
                    consumers.extend([("public",collector.run_public),("personal",collector.run_personal)])
                pipe.send("ready")
            else:
                worker = BootstrapWorker(PublicQueue(database), PersonalQueue(store), adapters)
                consumers = [("bootstrap", worker.run_once)]
            throttle = FailureThrottle()
            lanes = [Thread(target=consume, args=(stop, step, throttle, i * 2), daemon=True, name=name)
                     for i, (name, step) in enumerate(consumers)]
            for lane in lanes:
                lane.start()
            emit_event("worker.started")
            while not stop.wait(1):
                if not all(lane.is_alive() for lane in lanes):
                    stop.set()
                    raise RuntimeError("Queue consumer stopped")
            for lane in lanes:
                lane.join(timeout=3)
        finally:
            store.close()
    finally:
        database.close()
        emit_event("worker.stopped")
        flush(1)


def main(pipe: Connection | None = None) -> None:
    stop = Event()

    def request_stop(signum: int, frame: FrameType | None) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    try:
        run_worker(stop, pipe=pipe)
    except Exception as exc:
        emit_failure("worker.bootstrap_dependency", exc)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
