from threading import Event

from studgroup_worker.main import run_worker


def test_worker_stops_when_signaled() -> None:
    stop = Event()
    stop.set()
    run_worker(stop)
