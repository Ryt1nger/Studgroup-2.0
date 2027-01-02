"""Read-only collection in separate public and authenticated browser contexts."""

import asyncio
import re
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from studgroup.ranepa_browser import _verify_group, read_week, wait_for_captcha_resolution
from studgroup.ranepa_public import read_public_browser

from studgroup_api.adapters.admin_diagnostics import Code, publish
from studgroup_api.adapters.ranepa_access import (
    CabinetStatus,
    GroupStatus,
    discover_public_group,
    inspect_cabinet,
    trusted_origin,
)
from studgroup_api.adapters.university_account_crypto import EnvelopeCipher
from studgroup_api.application.academic_data import pack
from studgroup_api.application.lease_guard import check_lease, guarded
from studgroup_api.application.lk_worker import authorize, isolated_page, restored_storage_state
from studgroup_api.domain.bootstrap import (
    BootstrapFailure,
    Collection,
    PersonalResult,
    PersonalTask,
    PublicResult,
    PublicTask,
    RealEnrollment,
)
from studgroup_api.manual.ranepa_manual_captcha import ManualBridge
from studgroup_api.storage.bootstrap_ydb import validated
from studgroup_api.storage.ydb import YdbStore
from studgroup_api.storage.ydb_repository import YdbRepository

MOSCOW = ZoneInfo("Europe/Moscow")
BASE = "https://my.ranepa.ru/lk/student/"
Row = dict[str, Any]


def timetable(weeks: list[Any], source: str, group: str) -> Row:
    rows = []
    for week in weeks:
        for lesson in week.indexed().values():
            rows.append(
                dict(
                    day=lesson.day.isoformat(),
                    starts=lesson.starts.isoformat(),
                    ends=lesson.ends.isoformat(),
                    subject=lesson.subject,
                    teacher=lesson.teacher,
                    room=lesson.room,
                    lesson_type=lesson.lesson_type,
                    stream_label=lesson.subgroup_hint,
                    cancelled=lesson.cancelled,
                    choice_generic=lesson.choice_generic,
                    has_alternatives=lesson.has_alternatives,
                    personal_verified=source == "lk",
                    id=lesson.upstream_id,
                    sdo=getattr(lesson, "sdo", None),
                )
            )
    if not weeks or any(
        week.week_end != week.week_start + timedelta(days=6)
        or (i and week.week_start != weeks[i - 1].week_end + timedelta(days=1))
        for i, week in enumerate(weeks)
    ):
        raise BootstrapFailure("incomplete_collection")
    publish(Code.PUBLIC_LESSONS if source == "public" else Code.PERSONAL_LESSONS, count=len(rows))
    result = dict(
        source=source,
        group=group,
        confirmed=True,
        period=[weeks[0].week_start.isoformat(), weeks[-1].week_end.isoformat()],
        lessons=rows,
    )
    if not rows:
        result["empty_confirmed"] = True
    return result


def grades(cards: list[list[str]]) -> list[Row]:
    result = []
    for name, value in cards:
        m = re.fullmatch(
            r"(\d{1,3}(?:[.,]\d+)?)\s*(?:%|балл(?:ов|а)?|/\s*100)?", value.strip(), re.I
        )
        if not name.strip() or not m or (score := float(m[1].replace(",", "."))) > 100:
            raise BootstrapFailure("incomplete_collection")
        result.append(dict(subject=name, score=score))
    return result


def attendance(cards: list[Row]) -> list[Row]:
    result = []
    for card in cards:
        states: Row = {}
        for label, value in card["metrics"]:
            label = " ".join(label.casefold().replace("ё", "е").split())
            if "не отмеч" in label:
                key = "unmarked"
            elif "неуваж" in label or "без уваж" in label:
                key = "unexcused"
            elif "уваж" in label:
                key = "excused"
            elif "присут" in label or "посещено" in label:
                key = "present"
            else:
                continue
            if key in states or not re.search(r"\d", value):
                raise BootstrapFailure("incomplete_collection")
            states[key] = value
        if not card["subject"] or len(states) != 4:
            raise BootstrapFailure("incomplete_collection")
        result.append(dict(subject=card["subject"], states=states))
    return result


class SessionOnly:
    def __init__(self, page: Any) -> None:
        self.page = page

    def __getattr__(self, key: str) -> Any:
        if key == "get_by_placeholder" or not trusted_origin(self.page.url):
            raise BootstrapFailure("lk_context_rejected", retryable=False)
        return getattr(self.page, key)


class RanepaAdapters:
    def __init__(
        self, store: YdbStore, cipher: EnvelopeCipher, allowed: frozenset[int], bridge: ManualBridge
    ) -> None:
        self.store, self.cipher, self.allowed, self.bridge = store, cipher, allowed, bridge

    async def manual(self, page: Any) -> None:
        await self.bridge.offer_manual_captcha(page)
        outcome = await wait_for_captcha_resolution(page)
        if outcome not in {
            "challenge_page_changed_unverified",
            "challenge_login_visible_after_drag",
        }:
            raise BootstrapFailure("captcha_unavailable")

    def public(self, task: PublicTask) -> PublicResult:
        return asyncio.run(guarded(lambda: self._public(task)))

    async def _public(self, task: PublicTask) -> PublicResult:
        if task.institution_id != "ranepa":
            raise BootstrapFailure("source_rejected", retryable=False)
        async with isolated_page(None) as page:
            for _ in range(3):
                found = await discover_public_group(page, task.group_code)
                if found.status == GroupStatus.ACTION_REQUIRED:
                    await self.manual(page)
                    continue
                if not found.source_group_id:
                    raise BootstrapFailure("source_unavailable")
                try:
                    weeks = await read_public_browser(
                        page,
                        task.group_code,
                        found.source_group_id,
                        datetime.now(MOSCOW).date(),
                        selected=True,
                    )
                except RuntimeError as err:
                    if str(err) != "captcha_required":
                        raise
                    await self.manual(page)
                    continue
                data = timetable(list(weeks), "public", str(found.source_group_id))
                data["code"] = task.group_code
                body = pack(data)
                return PublicResult(sha256(body.encode()).hexdigest(), body)
        raise BootstrapFailure("captcha_unavailable")

    async def section(self, page: Any, path: str, code: str) -> None:
        await check_lease(False)
        for _ in range(3):
            response = await page.goto(BASE + path, wait_until="domcontentloaded", timeout=30000)
            for _ in range(100):
                state = await inspect_cabinet(page)
                if state == CabinetStatus.ACTION_REQUIRED:
                    await self.manual(page)
                    break
                if state == CabinetStatus.UNEXPECTED_ORIGIN:
                    raise BootstrapFailure("lk_context_rejected", retryable=False)
                if state == CabinetStatus.LOGIN_REQUIRED:
                    raise BootstrapFailure("lk_session_expired")
                if state == CabinetStatus.SESSION_VISIBLE:
                    if (
                        not response
                        or response.status != 200
                        or urlsplit(page.url).path != urlsplit(BASE + path).path
                    ):
                        raise BootstrapFailure("source_unavailable")
                    if not await _verify_group(page, code):
                        raise BootstrapFailure("group_mismatch", retryable=False)
                    return
                await page.wait_for_timeout(300)
            else:
                raise BootstrapFailure("source_unavailable")
        raise BootstrapFailure("captcha_unavailable")

    def personal(self, task: PersonalTask) -> PersonalResult:
        def load(repo: YdbRepository) -> tuple[Any, str]:
            access = authorize(repo, task, self.allowed)
            selection = repo.get_group_selection(task.user_id)
            if (
                not selection
                or repo.university_account_state(
                    task.user_id, task.institution_id
                ).verified_revision
                != task.account_revision
            ):
                raise BootstrapFailure("authorization_changed", retryable=False)
            return access, selection.group.group_code

        access, code = validated(self.store, load)
        state = restored_storage_state(access, self.cipher)
        if not state:
            raise BootstrapFailure("lk_session_missing")

        async def collect() -> PersonalResult:
            async with isolated_page(state) as page:
                data = await self.read_account(page, code)
                proof = RealEnrollment(
                    task.user_id,
                    task.account_revision,
                    code,
                    task.selection_version,
                    UUID(access.storage_id),
                    UUID(access.access_id),
                    datetime.now(UTC),
                )
                return PersonalResult(
                    data.revision(),
                    uuid4().hex,
                    uuid4().hex,
                    task.group_id,
                    True,
                    True,
                    True,
                    proof,
                    data,
                )

        return asyncio.run(guarded(collect))

    async def read_account(self, page: Any, code: str) -> Collection:
        await self.section(page, "schedule", code)
        monday = datetime.now(MOSCOW).date()
        monday -= timedelta(days=monday.weekday())
        weeks = []
        for offset in range(5):
            await check_lease(False)
            start = monday + timedelta(weeks=offset)
            for _ in range(3):
                week = await read_week(SessionOnly(page), "", "", code, start, allow_empty=True)
                # The legacy reader maps browser exceptions to a generic
                # result. Never submit credentials from collection code.
                if week.status == "source_unavailable":
                    current = await inspect_cabinet(page)
                    if current == CabinetStatus.LOGIN_REQUIRED:
                        raise BootstrapFailure("lk_session_expired")
                    if current == CabinetStatus.UNEXPECTED_ORIGIN:
                        raise BootstrapFailure("lk_context_rejected", retryable=False)
                if week.status == "captcha_required":
                    await self.manual(page)
                    continue
                if (
                    week.status != "preview_only"
                    or not week.snapshot
                    or week.snapshot.week_start != start
                ):
                    raise BootstrapFailure("source_unavailable")
                weeks.append(week.snapshot)
                break
            else:
                raise BootstrapFailure("captcha_unavailable")
        schedule = timetable(weeks, "lk", code)
        await self.section(page, "grade-book", code)
        elements = page.locator(".dashboard-academic-horizontal__row:visible")
        await elements.first.wait_for()
        marks = grades(
            await elements.evaluate_all("""rows=>rows.map(r=>[
          r.querySelector('.dashboard-academic-horizontal__label')?.innerText.trim()||'',
          r.querySelector('.dashboard-academic-horizontal__score')?.innerText.trim()||
          r.querySelector('.dashboard-academic-horizontal__progress-value')?.innerText.trim()||''])""")
        )
        publish(Code.GRADE_ROWS, count=len(marks))
        await self.section(page, "attendance", code)
        cards = page.locator(".attendance__card:visible")
        await cards.first.wait_for()
        records = attendance(
            await cards.evaluate_all("""rows=>rows.map(r=>({
          subject:r.querySelector('.attendance__card-title')?.innerText.trim(),
          metrics:[...r.querySelectorAll('.attendance__metric')].map(m=>[
          m.querySelector('.attendance__label-full')?.textContent.trim()||'',
          m.querySelector('.attendance__metric-value')?.innerText.trim()||''])}))""")
        )
        totals = await page.locator(".attendance__tile:visible").evaluate_all("""rows=>rows.map(r=>({
          label:r.querySelector('.attendance__label-full')?.textContent.trim(),
          percent:r.querySelector('.attendance__tile-percent')?.innerText.trim(),
          count:r.querySelector('.attendance__tile-count')?.innerText.trim()}))""")
        if not marks or not records:
            raise BootstrapFailure("incomplete_collection")
        publish(Code.ATTENDANCE_ROWS, count=len(records))
        await self.section(page, "education-plan", code)
        plan = await tables(page, ".education-plan-table")
        publish(Code.PLAN_ROWS, count=len(plan))
        await self.section(page, "grade-book/disciplines", code)
        book = await tables(page, "table")
        if await inspect_cabinet(page) != CabinetStatus.SESSION_VISIBLE or not await _verify_group(
            page, code
        ):
            raise BootstrapFailure("authorization_changed", retryable=False)
        return Collection(
            pack(schedule),
            pack(dict(source="attendance", cards=records, tiles=totals)),
            pack(
                dict(
                    source="grade-book",
                    current=marks,
                    plan=plan or None,
                    disciplines=book or None,
                )
            ),
        )


async def tables(page: Any, selector: str) -> list[Row]:
    rows = page.locator(selector + ":visible")
    try:
        await rows.first.wait_for(timeout=5000)
    except Exception:
        return []
    data: list[Row] = await rows.evaluate_all("""ts=>ts.flatMap(t=>{
      const headers=[...t.querySelectorAll('thead th')].map(c=>c.innerText.trim());
      if(!headers.length||headers.some(h=>!h)||new Set(headers).size!==headers.length)return [];
      return [...t.querySelectorAll('tbody tr')].filter(r=>r.cells.length===headers.length)
      .map(r=>Object.fromEntries(headers.map((h,i)=>[h,r.cells[i].innerText.trim()])))
    })""")
    return data
