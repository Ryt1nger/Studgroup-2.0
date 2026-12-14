"""Optional step 3 check using an isolated, network-free test browser fixture."""

import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

from studgroup_api.adapters.ranepa_access import CabinetStatus, login_cabinet
from studgroup_api.domain.registration import RegistrationCode, RegistrationError
from studgroup_api.domain.university_account import Credentials

PageFactory = Callable[[], AbstractAsyncContextManager[Any]]


async def _check(factory: PageFactory, credentials: Credentials) -> CabinetStatus:
    async with asyncio.timeout(95), factory() as page:
        if page.url != "about:blank":
            return CabinetStatus.UNAVAILABLE
        return await login_cabinet(
            page, credentials.login, credentials.password, require_submission=True
        )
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
