import signal
from threading import Event
from types import FrameType

from studgroup_api.observability import configure_logging, emit_event


def run_worker(stop: Event) -> None:
    configure_logging()
    emit_event("worker.started")
    try:
        # No scheduler, polling, external requests or fabricated queue yet.
        stop.wait()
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
