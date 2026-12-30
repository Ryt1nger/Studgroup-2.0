from threading import Event

from studgroup_worker.main import run_worker


def test_worker_stops_when_signaled() -> None:
    stop = Event()
    stop.set()
    run_worker(stop)


def test_standalone_worker_waits_without_pilot_settings(monkeypatch):
    from unittest.mock import Mock

    from studgroup_worker import main

    stop = Mock(spec=Event)
    stop.is_set.return_value = False
    config = Mock(side_effect=RuntimeError("disabled worker must not require DB credentials"))
    monkeypatch.setattr(main, "Settings", config)
    run_worker(stop)
    config.assert_not_called()
    stop.wait.assert_called_once_with()
