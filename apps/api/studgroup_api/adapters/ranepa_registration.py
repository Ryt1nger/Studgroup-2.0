"""Run the original browser flow on an isolated browser page, outside DB transactions."""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

from studgroup.ranepa_browser import _open, _state, wait_for_captcha_resolution

from studgroup_api.adapters.admin_diagnostics import Code, publish
from studgroup_api.adapters.ranepa_access import (
    CABINET_URL,
    CabinetStatus,
    inspect_cabinet,
    trusted_origin,
)
from studgroup_api.application.lease_guard import guarded
from studgroup_api.domain.bootstrap import BootstrapFailure
from studgroup_api.domain.registration import RegistrationCode, RegistrationError
from studgroup_api.domain.university_account import Credentials

PageFactory = Callable[[], AbstractAsyncContextManager[Any]]


class _Submit:
    def __init__(self, button: Any) -> None:
        self.button = button

    async def click(self, **kwargs: Any) -> None:
        await self.button.click(**kwargs)
        publish(Code.LK_FORM_SUBMITTED)
        publish(Code.LK_RESPONSE_WAIT)


class _Page:
    def __init__(self, page: Any) -> None:
        self.page = page
        self.submitted = False
        self.document_ok = False

    @property
    def url(self) -> str:
        return str(self.page.url)

    def check(self) -> None:
        if not trusted_origin(self.url):
            raise ValueError("unexpected_origin")

    async def goto(self, url: str, **kwargs: Any) -> Any:
        if not trusted_origin(url):
            raise ValueError("unexpected_origin")
        publish(Code.LK_PAGE_OPEN)
        response = await self.page.goto(url, **kwargs)
        self.document_ok = response is not None and response.status == 200
        if self.document_ok:
            publish(Code.LK_PAGE_LOADED)
        self.check()
        return response

    def __getattr__(self, name: str) -> Any:
        self.check()
        return getattr(self.page, name)

    def get_by_role(self, *args: Any, **kwargs: Any) -> Any:
        self.check()
        if self.submitted:
            raise ValueError("duplicate_submission")
        self.submitted = True
        return _Submit(self.page.get_by_role(*args, **kwargs))


Manual = Callable[[Any], Awaitable[None]]
Verified = Callable[[Any, bool], Awaitable[None]]


async def _check(
    factory: PageFactory, credentials: Credentials, *, manual: Manual | None = None,
    restored: bool = False, verified: Verified | None = None,
) -> CabinetStatus:
    async with asyncio.timeout(480 if manual else 200), factory() as raw:
        if raw.url != "about:blank":
            return CabinetStatus.UNAVAILABLE
        page = _Page(raw)
        async def open_login() -> str:
            try:
                result = await _open(page, credentials.login, credentials.password)
            except Exception:
                # The gateway may replace a form while it is being filled.
                if manual is None or await _state(page) != "captcha_required":
                    raise
                result = "captcha_required"
            if result in {"http_403", "http_429", "timeout"} and manual is not None:
                if await _state(page) == "captcha_required":
                    return "captcha_required"
            return result

        state = await open_login()
        for _ in range(4):
            if state == "captcha_required":
                if manual is not None:
                    await manual(raw)
                # Allow a slow redirect to settle on this tab. The owner never
                # declares success and no second password submission is allowed.
                for _ in range(5 if manual else 1):
                    outcome = await wait_for_captcha_resolution(page)
                    if outcome not in {"challenge_unresolved_after_wait", "challenge_state_unavailable"}:
                        break
                    await page.wait_for_timeout(250)
                if outcome == "challenge_still_visible_after_wait" and manual is not None:
                    continue
                if outcome in {"challenge_still_visible_after_wait", "challenge_unresolved_after_wait"}:
                    return CabinetStatus.ACTION_REQUIRED
                if outcome == "challenge_other_state_after_drag" and await _state(page) == "login_failed":
                    return CabinetStatus.INVALID_CREDENTIALS
                if outcome not in {"challenge_login_visible_after_drag", "challenge_page_changed_unverified"}:
                    return CabinetStatus.UNAVAILABLE
                if not page.submitted:
                    state = await open_login()
                    if state == "captcha_required":
                        continue
                else:
                    state = "rendered"
            if state == "login_failed":
                return CabinetStatus.INVALID_CREDENTIALS
            if state != "rendered" or not (page.submitted or restored):
                return CabinetStatus.UNAVAILABLE
            if verified is None and manual is None:
                return await inspect_cabinet(page)
            # A fresh protected response and the authenticated UI must agree.
            # A redirect, login form, spinner or a vanished widget is insufficient.
            response = await page.goto(CABINET_URL, wait_until="domcontentloaded", timeout=25000)
            if response is None:
                return CabinetStatus.UNAVAILABLE
            for _ in range(100):
                status = await inspect_cabinet(page)
                if status == CabinetStatus.ACTION_REQUIRED:
                    if manual is None:
                        return status
                    state = "captcha_required"
                    break
                if status == CabinetStatus.SESSION_VISIBLE:
                    if not page.document_ok or await _state(page) != "rendered":
                        return CabinetStatus.UNAVAILABLE
                    page.check()
                    publish(Code.LK_SESSION_VISIBLE)
                    if verified is not None:
                        await verified(raw, not page.submitted)
                    return status
                if status == CabinetStatus.LOGIN_REQUIRED and restored and not page.submitted:
                    state = await open_login()
                    break
                if status != CabinetStatus.PENDING:
                    return status
                await page.wait_for_timeout(250)
            else:
                return CabinetStatus.UNAVAILABLE
        return CabinetStatus.ACTION_REQUIRED


def check_login(
    factory: PageFactory, credentials: Credentials, *, manual: Manual | None = None,
    restored: bool = False, verified: Verified | None = None, leased: bool = False,
) -> None:
    async def work() -> CabinetStatus:
        return await _check(factory, credentials, manual=manual, restored=restored, verified=verified)

    try:
        status = asyncio.run(guarded(work) if leased else work())
    except BootstrapFailure:
        raise
    except Exception:
        status = CabinetStatus.UNAVAILABLE
    if status == CabinetStatus.SESSION_VISIBLE:
        return
    code = {
        CabinetStatus.INVALID_CREDENTIALS: RegistrationCode.LK_REJECTED,
        CabinetStatus.ACTION_REQUIRED: RegistrationCode.LK_ACTION,
    }.get(status, RegistrationCode.LK_UNAVAILABLE)
    raise RegistrationError(code)
