"""RANEPA access only: normal login and public group discovery.

The caller supplies a fresh, isolated browser page and owns its lifetime.
No collection, scheduling, persistence, CAPTCHA solving or access grants.
"""

import asyncio
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from studgroup_api.adapters.admin_diagnostics import Code, current_run, publish
from studgroup_api.domain.academic_group import normalize_group_code
from studgroup_api.domain.registration import RegistrationError

PUBLIC_URL = "https://my.ranepa.ru/schedule/"
# Legacy observed login entry, not a request to parse timetable data.
CABINET_URL = "https://my.ranepa.ru/lk/student/schedule"
HOST = "my.ranepa.ru"

CHALLENGE_MARKERS = ("captcha", "капча", "проверка, что вы не робот", "вы точно не робот")
REJECTION_MARKERS = (
    "неверный логин или пароль",
    "неправильный логин или пароль",
    "неверный пароль",
    "некорректный логин или пароль",
    "invalid credentials",
    "invalid username or password",
)


class CabinetStatus(StrEnum):
    LOGIN_REQUIRED = "login_required"
    ACTION_REQUIRED = "action_required"
    INVALID_CREDENTIALS = "invalid_credentials"
    SESSION_VISIBLE = "session_visible"
    PENDING = "pending"
    UNAVAILABLE = "source_unavailable"
    UNEXPECTED_ORIGIN = "unexpected_origin"


class GroupStatus(StrEnum):
    FOUND = "found"
    NOT_FOUND = "group_not_found"
    AMBIGUOUS = "ambiguous_group"
    UNCONFIRMED = "group_identity_not_confirmed"
    ACTION_REQUIRED = "action_required"
    INVALID_CODE = "invalid_group_code"
    UNAVAILABLE = "source_unavailable"


@dataclass(frozen=True)
class PublicGroupResult:
    status: GroupStatus
    source_group_id: UUID | None = None

    def __post_init__(self) -> None:
        if (self.status == GroupStatus.FOUND) != (self.source_group_id is not None):
            raise ValueError("invalid_group_result")


def trusted_origin(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return (
            parts.scheme == "https"
            and parts.hostname == HOST
            and parts.username is None
            and parts.password is None
            and parts.port in (None, 443)
        )
    except ValueError:
        return False


def challenge_visible(title: str, body: str) -> bool:
    return any(marker in (title + "\n" + body).casefold() for marker in CHALLENGE_MARKERS)


def exact_group_label(label: str, code: str) -> bool:
    """Compare the whole code, allowing only an explicitly separated faculty label.

    The legacy UI displayed 'CODE / faculty'. A slash within a code is
    significant, as are alphabet, digits and leading zeros.
    """
    prefix = label.strip().partition(" / ")[0]
    try:
        return normalize_group_code(prefix) == normalize_group_code(code)
    except RegistrationError:
        return False


def schedule_identity(url: str, body: str, code: str) -> UUID | None:
    """Require both the canonical URL identity and a matching visible title."""
    if not trusted_origin(url):
        return None
    parts = urlsplit(url)
    params = parse_qs(parts.query, keep_blank_values=True)
    if (
        parts.path.rstrip("/") != "/schedule"
        or params.get("type") != ["schedule"]
        or params.get("by") not in (["agroup"], ["group"])
        or len(params.get("f", [])) != 1
    ):
        return None
    try:
        source_id = UUID(params["f"][0])
    except ValueError:
        return None
    if str(source_id) != params["f"][0]:
        return None
    for line in body.splitlines():
        match = re.fullmatch(r"\s*расписание\s*:\s*(.+)", line, re.IGNORECASE)
        if match and exact_group_label(match[1], code):
            return source_id
    return None


async def inspect_cabinet(page: Any) -> CabinetStatus:
    """Observe a normal browser; session_visible is not verified enrollment."""
    if not trusted_origin(str(page.url)):
        return CabinetStatus.UNEXPECTED_ORIGIN
    try:
        title = str(await page.title())
        body = str(await page.locator("body").inner_text(timeout=5000))
        if not trusted_origin(str(page.url)):
            return CabinetStatus.UNEXPECTED_ORIGIN
        if challenge_visible(title, body):
            return CabinetStatus.ACTION_REQUIRED
        if any(marker in body.casefold() for marker in REJECTION_MARKERS):
            return CabinetStatus.INVALID_CREDENTIALS
        if await page.locator('input[type="password"]').first.is_visible():
            return CabinetStatus.LOGIN_REQUIRED
        path = urlsplit(str(page.url)).path
        if path.startswith("/lk/student/") and await page.locator(
            ".mobile-header__avatar"
        ).first.is_visible():
            return CabinetStatus.SESSION_VISIBLE
        return CabinetStatus.PENDING
    except Exception:
        return CabinetStatus.UNAVAILABLE


async def login_cabinet(page: Any, login: str, password: str) -> CabinetStatus:
    """One explicit normal form submission on the trusted university origin.

    Never submits again automatically. A challenge is returned to the caller
    for an authorized human/official flow on that same isolated page.
    The caller must separately verify account identity and academic enrollment.
    """
    run = current_run()

    def finish(state: CabinetStatus) -> CabinetStatus:
        code = {
            CabinetStatus.ACTION_REQUIRED: Code.LK_ACTION_REQUIRED,
            CabinetStatus.INVALID_CREDENTIALS: Code.LK_LOGIN_REJECTED,
            CabinetStatus.SESSION_VISIBLE: Code.LK_SESSION_VISIBLE,
            CabinetStatus.PENDING: Code.LK_AUTH_FAILED,
        }.get(state, Code.LK_AUTH_FAILED)
        publish(code, run=run)
        return state

    if not login or not password:
        return finish(CabinetStatus.INVALID_CREDENTIALS)
    try:
        async with asyncio.timeout(90):
            publish(Code.LK_PAGE_OPEN, run=run)
            response = await page.goto(
                CABINET_URL, wait_until="domcontentloaded", timeout=25000
            )
            if response is not None and response.status == 200:
                publish(Code.LK_PAGE_LOADED, run=run)
            state = await inspect_cabinet(page)
            if state == CabinetStatus.ACTION_REQUIRED:
                return finish(state)
            if response is None or response.status != 200:
                return finish(CabinetStatus.UNAVAILABLE)
            for _ in range(24):
                if state != CabinetStatus.PENDING:
                    break
                await asyncio.sleep(0.5)
                state = await inspect_cabinet(page)
            if state != CabinetStatus.LOGIN_REQUIRED:
                return finish(state)
            if not trusted_origin(str(page.url)):
                return finish(CabinetStatus.UNEXPECTED_ORIGIN)
            publish(Code.LK_FORM_FOUND, run=run)
            await page.get_by_placeholder("Логин", exact=True).fill(login, timeout=8000)
            if not trusted_origin(str(page.url)):
                return finish(CabinetStatus.UNEXPECTED_ORIGIN)
            await page.locator('input[type="password"]').fill(password, timeout=8000)
            if not trusted_origin(str(page.url)):
                return finish(CabinetStatus.UNEXPECTED_ORIGIN)
            publish(Code.LK_FORM_FILLED, run=run)
            await page.get_by_role("button", name="Войти", exact=True).click(timeout=8000)
            publish(Code.LK_FORM_SUBMITTED, run=run)
            publish(Code.LK_RESPONSE_WAIT, run=run)
            for _ in range(90):
                state = await inspect_cabinet(page)
                if state not in (CabinetStatus.LOGIN_REQUIRED, CabinetStatus.PENDING):
                    return finish(state)
                await asyncio.sleep(0.5)
            return finish(CabinetStatus.PENDING)
    except Exception:
        # Never serialize external exceptions, page contents, credentials or URLs.
        return finish(CabinetStatus.UNAVAILABLE)


async def discover_public_group(page: Any, code: str) -> PublicGroupResult:
    """Type the supplied official code into the public site's ordinary search.

    Do not guess UUIDs or scan timetable cards. The only output is a verified
    source-group reference. No credentials are used for this independent page.
    """
    try:
        normalize_group_code(code)
    except RegistrationError:
        return PublicGroupResult(GroupStatus.INVALID_CODE)
    try:
        async with asyncio.timeout(60):
            response = await page.goto(
                PUBLIC_URL, wait_until="domcontentloaded", timeout=25000
            )
            if not trusted_origin(str(page.url)):
                return PublicGroupResult(GroupStatus.UNCONFIRMED)
            body = str(await page.locator("body").inner_text(timeout=5000))
            if challenge_visible(str(await page.title()), body):
                return PublicGroupResult(GroupStatus.ACTION_REQUIRED)
            if response is None or response.status != 200:
                return PublicGroupResult(GroupStatus.UNAVAILABLE)
            tab = page.get_by_text("Академ. группы", exact=False).first
            if await tab.is_visible():
                await tab.click(timeout=5000)
            control = page.locator("#schedule-control-input, input.schedule-control-input").first
            await control.wait_for(state="visible", timeout=15000)
            if not trusted_origin(str(page.url)):
                return PublicGroupResult(GroupStatus.UNCONFIRMED)
            await control.fill("", timeout=5000)
            await control.press_sequentially(code, timeout=5000)
            options = page.locator('[role="option"], li')
            matches: list[Any] = []
            previous: tuple[str, ...] = ()
            for _ in range(20):
                if not trusted_origin(str(page.url)):
                    return PublicGroupResult(GroupStatus.UNCONFIRMED)
                body = str(await page.locator("body").inner_text(timeout=5000))
                if challenge_visible(str(await page.title()), body):
                    return PublicGroupResult(GroupStatus.ACTION_REQUIRED)
                count = await options.count()
                if count > 200:
                    return PublicGroupResult(GroupStatus.AMBIGUOUS)
                matches = []
                labels: list[str] = []
                for i in range(count):
                    option = options.nth(i)
                    if await option.is_visible():
                        label = str(await option.inner_text(timeout=3000))
                        if exact_group_label(label, code):
                            matches.append(option)
                            labels.append(label)
                if len(matches) > 1:
                    return PublicGroupResult(GroupStatus.AMBIGUOUS)
                observed = tuple(labels)
                if matches and observed == previous:
                    break
                previous = observed
                await asyncio.sleep(0.5)
            else:
                return PublicGroupResult(GroupStatus.NOT_FOUND)
            await matches[0].click(timeout=5000)
            if not trusted_origin(str(page.url)):
                return PublicGroupResult(GroupStatus.UNCONFIRMED)
            submit = page.get_by_role("button", name="Смотреть расписание", exact=True)
            if await submit.is_visible():
                await submit.click(timeout=5000)
            for _ in range(20):
                if not trusted_origin(str(page.url)):
                    return PublicGroupResult(GroupStatus.UNCONFIRMED)
                body = str(await page.locator("body").inner_text(timeout=5000))
                if challenge_visible(str(await page.title()), body):
                    return PublicGroupResult(GroupStatus.ACTION_REQUIRED)
                if parse_qs(urlsplit(str(page.url)).query).get("by") == ["group"]:
                    title = page.locator(".schedule-table-title:visible")
                    if await title.count() != 1:
                        await asyncio.sleep(.5)
                        continue
                    body = " ".join((await title.inner_text()).split())
                    if exact_group_label(body, code):
                        body = "Расписание: " + body
                source_id = schedule_identity(str(page.url), body, code)
                if source_id is not None:
                    return PublicGroupResult(GroupStatus.FOUND, source_id)
                await asyncio.sleep(0.5)
            return PublicGroupResult(GroupStatus.UNCONFIRMED)
    except Exception:
        return PublicGroupResult(GroupStatus.UNAVAILABLE)
