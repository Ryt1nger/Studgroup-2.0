"""Offline checks for the RANEPA access boundary."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest

from studgroup_api.adapters.ranepa_access import (
    CABINET_URL,
    PUBLIC_URL,
    CabinetStatus,
    GroupStatus,
    discover_public_group,
    exact_group_label,
    inspect_cabinet,
    login_cabinet,
    schedule_identity,
    trusted_origin,
)

SOURCE_ID = UUID("12345678-1234-4234-8234-123456789abc")
SCHEDULE = f"{PUBLIC_URL}?type=schedule&by=agroup&f={SOURCE_ID}"
CODE = "Э-ОБ-001"


@pytest.mark.parametrize(
    ("label", "matches"),
    [
        (CODE, True),
        ("э-об-001 / ЭМИТ", True),
        ("Э-ОБ-0010", False),
        ("Э-ОБ-001/2", False),
        ("Э-ОБ-01", False),
        ("Э-ОБ-001 2", False),
        ("Э-ОБ-001\u200b", False),
        ("Э-OB-001", False),
    ],
)
def test_exact_code(label: str, matches: bool) -> None:
    assert exact_group_label(label, CODE) is matches


@pytest.mark.parametrize(
    "url",
    [
        "http://my.ranepa.ru/schedule/",
        "https://my.ranepa.ru.evil.test/schedule/",
        "https://my.ranepa.ru@evil.test/schedule/",
        "https://someone@my.ranepa.ru/schedule/",
        "https://my.ranepa.ru:444/schedule/",
    ],
)
def test_wrong_origin(url: str) -> None:
    assert not trusted_origin(url)


def test_schedule_needs_matching_visible_title() -> None:
    assert schedule_identity(SCHEDULE, f"Расписание: {CODE}", CODE) == SOURCE_ID
    assert schedule_identity(SCHEDULE, f"Расписание: {CODE}/2", CODE) is None
    assert schedule_identity(SCHEDULE, f"Поиск: {CODE}", CODE) is None
    assert schedule_identity(SCHEDULE + "&f=" + str(SOURCE_ID), f"Расписание: {CODE}", CODE) is None
    assert schedule_identity(SCHEDULE.replace("agroup", "teacher"), f"Расписание: {CODE}", CODE) is None


def page_stub(url: str, title: str, body: str) -> MagicMock:
    page = MagicMock()
    page.url = url
    page.title = AsyncMock(return_value=title)
    page.goto = AsyncMock(return_value=SimpleNamespace(status=200))
    page.locator.return_value.inner_text = AsyncMock(return_value=body)
    page.locator.return_value.first.is_visible = AsyncMock(return_value=False)
    return page


def test_challenge_stops_both_flows_without_submission() -> None:
    public = page_stub(PUBLIC_URL, "Captcha", "Проверка, что вы не робот")
    result = asyncio.run(discover_public_group(public, CODE))
    assert result.status == GroupStatus.ACTION_REQUIRED
    assert result.source_group_id is None
    public.get_by_text.assert_not_called()
    cabinet = page_stub(CABINET_URL, "Captcha", "Проверка, что вы не робот")
    status = asyncio.run(login_cabinet(cabinet, "synthetic", "synthetic"))
    assert status == CabinetStatus.ACTION_REQUIRED
    cabinet.get_by_placeholder.assert_not_called()


def test_invalid_code_does_not_navigate() -> None:
    page = page_stub(PUBLIC_URL, "", "")
    assert asyncio.run(discover_public_group(page, "bad\ncode")).status == GroupStatus.INVALID_CODE
    page.goto.assert_not_called()


def test_rendered_body_alone_is_not_session() -> None:
    page = page_stub(CABINET_URL, "", "Расписание")
    assert asyncio.run(inspect_cabinet(page)) == CabinetStatus.PENDING


def test_unexpected_origin_never_submits_credentials() -> None:
    page = page_stub("https://evil.test/login", "", "Логин")
    assert asyncio.run(login_cabinet(page, "synthetic", "synthetic")) == CabinetStatus.UNEXPECTED_ORIGIN
    page.get_by_placeholder.assert_not_called()


def test_normal_login_submits_once() -> None:
    page = page_stub(CABINET_URL, "", "Логин")
    password = MagicMock()
    password.first.is_visible = AsyncMock(side_effect=[True, False])
    password.fill = AsyncMock()
    avatar = MagicMock()
    avatar.first.is_visible = AsyncMock(return_value=True)
    body = MagicMock()
    body.inner_text = AsyncMock(side_effect=["Логин", "Личный кабинет"])
    page.locator.side_effect = lambda selector: {
        "body": body, 'input[type="password"]': password, ".mobile-header__avatar": avatar
    }[selector]
    page.get_by_placeholder.return_value.fill = AsyncMock()
    page.get_by_role.return_value.click = AsyncMock()
    assert asyncio.run(login_cabinet(page, "synthetic", "synthetic")) == CabinetStatus.SESSION_VISIBLE
    page.get_by_role.return_value.click.assert_awaited_once()


def test_public_search_passes_code_unchanged() -> None:
    page = page_stub(PUBLIC_URL, "", "")
    control = MagicMock()
    control.first.wait_for = AsyncMock()
    control.first.fill = AsyncMock()
    control.first.press_sequentially = AsyncMock()
    option = MagicMock()
    option.is_visible = AsyncMock(return_value=True)
    option.inner_text = AsyncMock(return_value=CODE + " / ЭМИТ")

    async def choose(**kwargs: object) -> None:
        page.url = SCHEDULE

    option.click = AsyncMock(side_effect=choose)
    options = MagicMock()
    options.count = AsyncMock(return_value=1)
    options.nth.return_value = option
    body = MagicMock()
    body.inner_text = AsyncMock(side_effect=["", "", "", f"Расписание: {CODE}"])
    page.locator.side_effect = lambda selector: {
        "body": body, "#schedule-control-input, input.schedule-control-input": control, '[role="option"], li': options
    }[selector]
    page.get_by_text.return_value.first.is_visible = AsyncMock(return_value=False)
    page.get_by_role.return_value.is_visible = AsyncMock(return_value=False)
    result = asyncio.run(discover_public_group(page, CODE))
    assert result.status == GroupStatus.FOUND
    assert result.source_group_id == SOURCE_ID
    control.first.press_sequentially.assert_awaited_once_with(CODE, timeout=5000)
    option.click.assert_awaited_once()
