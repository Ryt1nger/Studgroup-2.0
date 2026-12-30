"""Port of StudGroup 26562ec ranepa_manual_captcha for the closed pilot.

Keep the one-time WebApp, scoped PNG and owner gestures in the worker.
No shared artwork table or automatic attempts. Only the original page
receives the owner's gestures. The login adapter verifies the result.
"""
import asyncio
import base64
import math
from concurrent.futures import Future
from dataclasses import dataclass, field
from multiprocessing.connection import Connection
from secrets import compare_digest, token_urlsafe
from threading import Event, Lock, Thread
from time import monotonic
from typing import Any
from uuid import UUID, uuid4

from studgroup_api.adapters.admin_diagnostics import Code, Config, publish
from studgroup_api.adapters.ranepa_access import trusted_origin
from studgroup_api.application.lease_guard import check_lease
from studgroup_api.domain.bootstrap import BootstrapFailure
from studgroup_api.manual.owner_controls import _apply_manual_rotation, preview

TTL = 240
MAX_IMAGE_BYTES = 900_000


def _b64(png: bytes) -> str:
    if not 100 <= len(png) <= MAX_IMAGE_BYTES or not png.startswith(
        bytes.fromhex("89504e470d0a1a0a")
    ):
        raise ValueError("unsafe_captcha_image")
    return base64.b64encode(png).decode("ascii")


@dataclass(repr=False)
class Challenge:
    loop: asyncio.AbstractEventLoop
    deadline: float
    image: str
    halves: tuple[str, str] | None = None
    frame: int = 0
    key: str = ""
    digest: str = ""
    actions: asyncio.Queue[tuple[dict[str, Any], Future[dict[str, Any]]]] = field(
        default_factory=lambda: asyncio.Queue(maxsize=1)
    )

    def view(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "access": self.key, "frame": self.frame, "screenshot": self.image,
            "expires_in": max(0, int(self.deadline - monotonic())),
        }
        if self.halves is not None:
            data.update(left=self.halves[0], right=self.halves[1])
        return data


def coordinates(drag: Any) -> bool:
    return (isinstance(drag, list) and len(drag) == 4 and
            all(type(v) in (float, int) and math.isfinite(v) and 0 <= v <= 1 for v in drag))


class ManualBridge:
    def __init__(self) -> None:
        self.active: dict[UUID, Challenge] = {}
        self.lock = Lock()

    def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        identifier = UUID(request["id"])
        with self.lock:
            item = self.active.get(identifier)
            if item is None or monotonic() >= item.deadline:
                return {}
            action = request["action"]
            if action == "state" and not item.key:
                item.key, item.digest = token_urlsafe(32), request["digest"]
                return item.view()
            if (not item.key or not compare_digest(item.key, request.get("access", ""))
                    or item.digest != request["digest"] or item.frame != request.get("frame")
                    or action not in {"move", "finish", "cancel", "answer"}
                    or (action == "move" and item.halves is not None)
                    or (action == "answer" and (item.halves is None or any(
                        type(v) is not int or not 0 <= v <= 359
                        for v in (request.get("angle_left"), request.get("angle_right"))
                    )))
                    or (action == "move" and not coordinates(request.get("drag")))):
                return {}
            item.frame += 1
            reply: Future[dict[str, Any]] = Future()
            item.loop.call_soon_threadsafe(item.actions.put_nowait, (request, reply))
        return reply.result(timeout=8)

    def serve(self, pipe: Connection, stop: Event) -> None:
        def dispatch() -> None:
            try:
                while not stop.is_set():
                    if pipe.poll(0.5):
                        message = pipe.recv()
                        try:
                            result = self.handle(message)
                        except Exception:
                            result = {}
                        pipe.send(result)
            except (OSError, EOFError):
                stop.set()

        Thread(target=dispatch, daemon=True, name="sg-private-controls").start()

    async def offer_manual_captcha(self, page: Any) -> None:
        if Config.from_env() is None:
            raise BootstrapFailure("captcha_unavailable", retryable=False)
        await check_lease(True)
        identifier = uuid4()
        region = await _region(page)
        image = await _capture(page, region)
        item = Challenge(asyncio.get_running_loop(), monotonic() + TTL, image, await preview(region))
        with self.lock:
            self.active[identifier] = item
        publish(Code.CAPTCHA_WAITING, challenge=identifier)
        try:
            async with asyncio.timeout(TTL):
                interacted = False
                while True:
                    try:
                        request, reply = await asyncio.wait_for(item.actions.get(), timeout=1)
                    except TimeoutError:
                        if page.is_closed() or not trusted_origin(page.url):
                            raise BootstrapFailure("source_unavailable") from None
                        # A slow provider can respond after the last frame was sent.
                        # Resume observation on the same tab without another gesture.
                        if interacted and not await _visible(page):
                            break
                        continue
                    try:
                        await check_lease(True)
                        if request["action"] == "cancel":
                            reply.set_result({"status": "cancelled"})
                            publish(Code.CAPTCHA_CANCELLED)
                            raise BootstrapFailure("captcha_cancelled", retryable=False)
                        if not await _visible(page):
                            reply.set_result({"status": "submitted"})
                            break
                        if request["action"] == "answer":
                            await _bounds(page, region)
                            angles = (request["angle_left"], request["angle_right"])
                            halves, item.halves = item.halves, None
                            if not halves or not await _apply_manual_rotation(page, region, angles, halves):
                                # A changed or consumed widget needs a fresh view.
                                # Keep the original page and observe the provider.
                                reply.set_result({"status": "changed"})
                                break
                            reply.set_result({"status": "submitted"})
                            break
                        if request["action"] == "move":
                            await _move(page, region, request["drag"])
                            interacted = True
                        # A user action never establishes a successful receipt.
                        for _ in range(6):
                            await asyncio.sleep(0.15)
                            if not await _visible(page):
                                break
                        if not await _visible(page):
                            reply.set_result({"status": "submitted"})
                            break
                        item.image = await _capture(page, region)
                        reply.set_result(item.view())
                    finally:
                        if not reply.done():
                            reply.set_result({})
        except TimeoutError:
            publish(Code.CAPTCHA_TIMEOUT)
            raise BootstrapFailure("captcha_expired") from None
        finally:
            with self.lock:
                self.active.pop(identifier, None)
            item.image = item.key = item.digest = ""
            item.halves = None
        await check_lease(False)


# Recognize the original two native controls even if the outer style changes.
WIDGET = (
    ".cpt .main, [data-captcha-challenge], #captcha, "
    ".card:has(input.slider-top):has(input.slider-bottom):has(.img-left-block):has(.img-right-block)"
)


async def _visible(page: Any) -> bool:
    if page.is_closed() or not trusted_origin(page.url):
        raise BootstrapFailure("source_unavailable")
    for attempt in range(5):
        try:
            return bool(await page.locator(WIDGET).filter(visible=True).first.is_visible())
        except Exception:
            if page.is_closed() or attempt == 4 or not trusted_origin(page.url):
                raise BootstrapFailure("source_unavailable") from None
            await asyncio.sleep(0.2)
    raise BootstrapFailure("source_unavailable")


async def _region(page: Any) -> Any:
    # Only the actual widget, never the full window, credentials or account page.
    if not trusted_origin(page.url):
        raise BootstrapFailure("source_rejected", retryable=False)
    region = page.locator(WIDGET).filter(visible=True)
    try:
        await region.first.wait_for(state="visible", timeout=6000)
        # Outer and inner selectors may identify the same challenge. Choose
        # the innermost safe visible widget, never an arbitrary first match.
        indices = await region.evaluate_all("""nodes => {
          const safe = nodes.map((el, i) => ({el, i, r: el.getBoundingClientRect()}))
            .filter(({el,r}) => el.isConnected && r.width >= 120 && r.width <= 900
              && r.height >= 100 && r.height <= 950
              && !el.querySelector('input:not([type="range"]):not([type="hidden"]),textarea,form,iframe'));
          return safe.filter(({el}) => !safe.some(s => s.el !== el && el.contains(s.el)))
            .map(s => s.i);
        }""")
        if len(indices) != 1:
            raise BootstrapFailure("captcha_widget_unsupported", retryable=False)
        handle = await region.nth(indices[0]).element_handle(timeout=3000)
        if handle is None:
            raise BootstrapFailure("captcha_widget_unsupported", retryable=False)
        return handle
    except BootstrapFailure:
        raise
    except Exception:
        raise BootstrapFailure("captcha_widget_unsupported", retryable=False) from None


async def _bounds(page: Any, region: Any) -> dict[str, float]:
    if not await _visible(page) or await region.query_selector('input:not([type="range"]):not([type="hidden"]),textarea,form,iframe'):
        raise BootstrapFailure("captcha_widget_unsupported", retryable=False)
    box = await region.bounding_box()
    if not box or not (120 <= box["width"] <= 900 and 100 <= box["height"] <= 950):
        raise BootstrapFailure("captcha_capture_failed", retryable=False)
    return {k: float(v) for k, v in box.items()}


async def _capture(page: Any, region: Any) -> str:
    await _bounds(page, region)
    try:
        png = await region.screenshot(type="png", timeout=3000)
        if not await _visible(page):
            raise BootstrapFailure("captcha_capture_failed", retryable=False)
        return "data:image/png;base64," + _b64(png)
    except BootstrapFailure:
        raise
    except Exception:
        raise BootstrapFailure("captcha_capture_failed", retryable=False) from None


async def _move(page: Any, region: Any, drag: list[float]) -> None:
    box = await _bounds(page, region)
    x, y, end_x, end_y = drag
    start = (box["x"] + x * box["width"], box["y"] + y * box["height"])
    end = (box["x"] + end_x * box["width"], box["y"] + end_y * box["height"])
    # Both endpoints must still hit the original, attached challenge element.
    if not await region.evaluate(
        "(el,pts) => el.isConnected && pts.every(([x,y]) => el.contains(document.elementFromPoint(x,y)))",
        [start, end],
    ):
        raise BootstrapFailure("captcha_unavailable")
    await page.mouse.move(*start)
    await page.mouse.down()
    try:
        await page.mouse.move(*end)
    finally:
        await page.mouse.up()
