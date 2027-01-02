"""One monotonic budget per synthetic request; nested calls never reset it."""
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from time import monotonic
from typing import ParamSpec, TypeVar

from studgroup_api.domain.telegram_connection import ConnectionCode, ConnectionError

REQUEST_SECONDS = 8.0
PHASE_SECONDS = 3.0
_deadline: ContextVar[float | None] = ContextVar("telegram_connection_deadline", default=None)
P = ParamSpec("P")
T = TypeVar("T")


@contextmanager
def request_budget() -> Iterator[None]:
    if _deadline.get() is not None:
        check_budget()
        yield
        return
    token = _deadline.set(monotonic() + REQUEST_SECONDS)
    try:
        yield
    finally:
        _deadline.reset(token)


def phase_deadline(*, seconds: float = PHASE_SECONDS) -> float:
    now = monotonic()
    overall = _deadline.get()
    if overall is not None and now >= overall:
        raise ConnectionError(ConnectionCode.DEPENDENCY)
    return min(now + seconds, overall) if overall is not None else now + seconds


def remaining_seconds() -> float:
    return phase_deadline() - monotonic()


def check_budget() -> None:
    overall = _deadline.get()
    if overall is not None and monotonic() >= overall:
        raise ConnectionError(ConnectionCode.DEPENDENCY)


def phase(fn: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    check_budget()
    result = fn(*args, **kwargs)
    # A commit may already have occurred. Surface failure, never assert rollback.
    check_budget()
    return result


def bounded(fn: Callable[P, T]) -> Callable[P, T]:
    @wraps(fn)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> T:
        with request_budget():
            return fn(*args, **kwargs)
    return wrapped
