"""Run the original browser flow on an isolated test page, outside DB transactions."""

import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

from studgroup.ranepa_browser import _open, wait_for_captcha_resolution

from studgroup_api.adapters.ranepa_access import CabinetStatus, inspect_cabinet, trusted_origin
from studgroup_api.domain.registration import RegistrationCode, RegistrationError
from studgroup_api.domain.university_account import Credentials

PageFactory = Callable[[], AbstractAsyncContextManager[Any]]


class _Page:
    def __init__(self, page: Any) -> None:
        self.page = page
        self.submitted = False

    @property
    def url(self) -> str:
        return str(self.page.url)

    def check(self) -> None:
        if not trusted_origin(self.url):
            raise ValueError("unexpected_origin")

    async def goto(self, url: str, **kwargs: Any) -> Any:
        if not trusted_origin(url):
            raise ValueError("unexpected_origin")
        response = await self.page.goto(url, **kwargs)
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
        return self.page.get_by_role(*args, **kwargs)


async def _check(factory: PageFactory, credentials: Credentials) -> CabinetStatus:
    async with asyncio.timeout(200), factory() as raw:
        if raw.url != "about:blank":
            return CabinetStatus.UNAVAILABLE
        page = _Page(raw)
        state = await _open(page, credentials.login, credentials.password)
        if state == "captcha_required":
            outcome = await wait_for_captcha_resolution(page)
            if outcome in {"challenge_still_visible_after_wait", "challenge_unresolved_after_wait"}:
                return CabinetStatus.ACTION_REQUIRED
            if outcome == "challenge_login_visible_after_drag" and not page.submitted:
                state = await _open(page, credentials.login, credentials.password)
            elif outcome == "challenge_page_changed_unverified":
                state = "rendered"
            else:
                return CabinetStatus.UNAVAILABLE
        if state == "login_failed":
            return CabinetStatus.INVALID_CREDENTIALS
        if state == "captcha_required":
            return CabinetStatus.ACTION_REQUIRED
        if state == "rendered" and page.submitted:
            return await inspect_cabinet(page)
    return CabinetStatus.UNAVAILABLE


def check_login(factory: PageFactory, credentials: Credentials) -> None:
    try:
        status = asyncio.run(_check(factory, credentials))
    except Exception:
        status = CabinetStatus.UNAVAILABLE
    if status == CabinetStatus.SESSION_VISIBLE:
        return
    code = {
        CabinetStatus.INVALID_CREDENTIALS: RegistrationCode.LK_REJECTED,
        CabinetStatus.ACTION_REQUIRED: RegistrationCode.LK_ACTION,
    }.get(status, RegistrationCode.LK_UNAVAILABLE)
    raise RegistrationError(code)
