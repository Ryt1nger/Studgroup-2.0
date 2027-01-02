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


def test_worker_cold_start_retries_dependency_without_weakening_schema_check() -> None:
    from unittest.mock import Mock

    from studgroup_api.domain.health import DependencyUnavailable
    from studgroup_worker.main import verify_dependencies

    database, store, stop = Mock(), Mock(), Mock(spec=Event)
    stop.is_set.return_value = False
    store.check.side_effect = [DependencyUnavailable(), None]
    verify_dependencies(database, store, stop)
    assert database.check.call_count == 2
    assert store.check.call_count == 2
    store.check.assert_called_with(budget=18.0)
    stop.wait.assert_called_once_with(2)


def test_worker_cold_start_failure_remains_fail_closed() -> None:
    from unittest.mock import Mock

    import pytest

    from studgroup_api.domain.health import DependencyUnavailable
    from studgroup_worker.main import verify_dependencies

    database, store, stop = Mock(), Mock(), Mock(spec=Event)
    stop.is_set.return_value = False
    store.check.side_effect = DependencyUnavailable()
    with pytest.raises(DependencyUnavailable):
        verify_dependencies(database, store, stop)
    assert store.check.call_count == 3


def test_worker_dependency_notice_is_rate_limited_and_backed_off(monkeypatch) -> None:
    from unittest.mock import Mock

    from studgroup_api.domain.health import DependencyUnavailable
    from studgroup_worker import main

    clock = Mock(side_effect=[0.0, 1.0, 121.0])
    report = Mock()
    monkeypatch.setattr(main, "monotonic", clock)
    monkeypatch.setattr(main, "emit_failure", report)
    throttle = main.FailureThrottle()
    for _ in range(3):
        throttle.failure(DependencyUnavailable())
    assert report.call_count == 2


def test_worker_idle_poll_and_failure_backoff_are_bounded(monkeypatch) -> None:
    from unittest.mock import Mock

    from studgroup_worker import main

    stop = Mock(spec=Event)
    stop.is_set.side_effect = [False, False, False, True]
    stop.wait.return_value = False
    step = Mock(side_effect=[False, RuntimeError(), RuntimeError()])
    main.consume(stop, step, Mock(), delay=2)
    assert [call.args[0] for call in stop.wait.call_args_list] == [2, 8, 5, 10]
