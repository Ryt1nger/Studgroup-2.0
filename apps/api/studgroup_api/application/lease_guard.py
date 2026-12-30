"""Renew only the exact claimed generation, including while a human is responding."""
import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TypeVar

from studgroup_api.domain.bootstrap import LEASE_SECONDS, BootstrapFailure

T = TypeVar("T")
_renew: ContextVar[Callable[[bool], bool] | None] = ContextVar("renew", default=None)
_waiting: ContextVar[asyncio.Event] = ContextVar("captcha_wait")


@contextmanager
def lease_guard(renew: Callable[[bool], bool]) -> Iterator[None]:
    token = _renew.set(renew)
    try:
        yield
    finally:
        _renew.reset(token)


async def check_lease(waiting: bool) -> None:
    renew = _renew.get()
    if renew is None or not await asyncio.to_thread(renew, waiting):
        raise BootstrapFailure("authorization_changed", retryable=False)
    if waiting:
        _waiting.get().set()
    else:
        _waiting.get().clear()


async def guarded(work: Callable[[], Awaitable[T]], timeout: int = 480) -> T:
    flag = asyncio.Event()
    marker = _waiting.set(flag)
    try:
        await check_lease(False)
        task = asyncio.create_task(_execute(work))
        try:
            async with asyncio.timeout(timeout):
                while True:
                    done, _ = await asyncio.wait({task}, timeout=LEASE_SECONDS / 6)
                    if done:
                        return task.result()
                    renew = _renew.get()
                    if renew is None or not await asyncio.to_thread(renew, flag.is_set()):
                        raise BootstrapFailure("authorization_changed", retryable=False)
        except TimeoutError:
            raise BootstrapFailure("timeout") from None
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    finally:
        _waiting.reset(marker)


async def _execute(work: Callable[[], Awaitable[T]]) -> T:
    return await work()
