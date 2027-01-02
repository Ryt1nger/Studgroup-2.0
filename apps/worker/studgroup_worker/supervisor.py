"""Gateway owns a private child. No TCP listener or shared CAPTCHA storage."""
import asyncio
import multiprocessing
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Lock
from typing import Any

from studgroup_worker.main import main


@asynccontextmanager
async def supervise(state: Any) -> AsyncIterator[None]:
    if not state.settings.staging_lk_worker_enabled:
        yield
        return
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    worker = ctx.Process(target=main, args=(child,), name="studgroup-bootstrap")
    lock = Lock()

    def controls(message: dict[str, Any]) -> dict[str, Any]:
        with lock:
            parent.send(message)
            if not parent.poll(10):
                # Prevent a delayed frame being returned to another challenge.
                parent.close()
                raise RuntimeError("Worker unavailable")
            result = parent.recv()
            return result if isinstance(result, dict) else {}

    worker.start()
    child.close()
    try:
        try:
            ready = await asyncio.to_thread(parent.poll, 90) and parent.recv() == "ready"
        except EOFError:
            ready = False
        if not ready:
            raise RuntimeError("Worker unavailable")
        state.controls = controls
        state.worker_alive = worker.is_alive
        yield
    finally:
        state.controls = None
        parent.close()
        if worker.is_alive():
            worker.terminate()
        await asyncio.to_thread(worker.join, 10)
        if worker.is_alive():
            worker.kill()
            await asyncio.to_thread(worker.join, 3)
