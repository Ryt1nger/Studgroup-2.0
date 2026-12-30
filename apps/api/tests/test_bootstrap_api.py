"""Native YDB/PG preparation queue, restart and final guard tests (synthetic only)."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from itertools import count
from uuid import UUID, uuid4

import pytest
import ydb
from sqlalchemy import text
from test_academic_group_api import app as group_app
from test_academic_group_api import code
from test_registration_api import check_error, client_for, context, launch, login, settings
from test_telegram_connection_api import candidate
from test_university_account_api import PATH as LK_PATH
from test_university_account_api import body_for, deletion, enrolled
from test_ydb_storage import synthetic_id

from studgroup_api.application.bootstrap_worker import BootstrapWorker
from studgroup_api.domain.bootstrap import (
    LEASE_SECONDS,
    PersonalResult,
    PublicResult,
)
from studgroup_api.domain.health import DependencyUnavailable
from studgroup_api.domain.telegram_connection import ChangeEvent, Member
from studgroup_api.main import create_app
from studgroup_api.storage.bootstrap_pg import PublicQueue
from studgroup_api.storage.bootstrap_ydb import PersonalQueue
from studgroup_api.storage.ydb import YdbStore

app = group_app
pytestmark = [pytest.mark.integration, pytest.mark.anyio]
PREP = "/registration/preparation"
COMPLETE = "/registration/complete"
TG = "/registration/telegram-connection"
TEST_PRIORITY = count(1000)


class SyntheticResults:
    def __init__(self):
        self.public_calls = []
        self.personal_calls = []

    def public(self, task):
        self.public_calls.append(task)
        # A successful group collection now materializes a timetable, not just
        # a receipt. Use only synthetic rows, but exercise the same persistence.
        start = datetime.now(UTC).date()
        body = json.dumps({
            "source": "public", "group": str(task.group_id), "code": task.group_code,
            "confirmed": True, "period": [start.isoformat(), (start + timedelta(days=6)).isoformat()],
            "lessons": [{"day": start.isoformat(), "starts": "09:00", "ends": "10:30",
                         "subject": "Synthetic lesson", "cancelled": False}],
        }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return PublicResult(sha256(body.encode()).hexdigest(), body)

    def personal(self, task):
        self.personal_calls.append(task)
        return PersonalResult(
            "synthetic-personal-v1", str(uuid4()), str(uuid4()), task.group_id,
            True, True, True,
        )


def priority(app, state):
    # Isolate test-owned tasks from previous regression fixtures in the shared
    # disposable DB. The production queue never accepts priorities from users.
    group = UUID(state["academic_group"]["id"])
    rank = next(TEST_PRIORITY)
    with app.state.database.transaction() as session:
        session.execute(text(
            "UPDATE studgroup_product.public_bootstrap_jobs SET priority=:priority WHERE group_id=:group"
        ), {"group": group, "priority": rank})
    def bump(repo):
        decl, params = repo.parameters("personal_bootstrap_jobs", {"user_id": state["user_id"], "priority": rank})
        repo.rows(f"{decl} UPDATE personal_bootstrap_jobs SET priority=$priority WHERE user_id=$user_id;", params)
    app.state.registration_store.run_native(bump)


def row(app, state):
    return app.state.registration_store.run_native(
        lambda repo: repo.one("personal_bootstrap_jobs", state["user_id"]),
    )


async def prepare_lk(client, state):
    body = await body_for(client, state)
    result = await client.put(LK_PATH, json=body, headers=context(state))
    assert result.status_code == 200
    return body


async def test_native_enqueue_shared_once_personal_generation_and_cancel(app):
    key = code()
    async with client_for(app) as a, client_for(app) as b:
        sa, sb = await enrolled(a, key=key), await enrolled(b, key=key)
        assert sa["academic_group"] == sb["academic_group"]
        group = UUID(sa["academic_group"]["id"])
        with app.state.database.transaction() as session:
            count = session.execute(text(
                "SELECT COUNT(*) FROM studgroup_product.public_bootstrap_jobs WHERE group_id=:group"
            ), {"group": group}).scalar_one()
        assert count == 1
        assert row(app, sa) is None and row(app, sb) is None
        body = await prepare_lk(a, sa)
        await prepare_lk(b, sb)
        assert row(app, sa)["account_revision"] == row(app, sb)["account_revision"] == 1
        original = row(app, sa)
        assert (await a.put(LK_PATH, json=body, headers=context(sa))).status_code == 200
        assert row(app, sa) == original
        status = (await a.get(PREP, headers=context(sa))).json()
        assert status["shared"]["status"] == status["personal"]["status"] == "queued"
        assert not status["can_complete"]
        check_error(await a.post(COMPLETE, json={}, headers=context(sa)), 409, "registration_preparation_required")
        check_error(await a.get(PREP, headers=context(sb)), 409, "session_context_mismatch")
        assert (await a.delete(LK_PATH, headers=deletion(sa, 1))).status_code == 200
        assert row(app, sa) is None and row(app, sb) is not None


async def test_native_expired_leases_reclaimed_and_old_result_fenced(app):
    async with client_for(app) as c:
        state = await enrolled(c)
        await prepare_lk(c, state)
        priority(app, state)
        now = datetime.now(UTC)
        pg, personal = PublicQueue(app.state.database), PersonalQueue(app.state.registration_store)
        first = pg.claim(now)
        old = personal.claim(now)
        assert first.task.group_id == old.task.group_id == UUID(state["academic_group"]["id"])
        assert old.task.user_id == UUID(state["user_id"])
        # Independent native pool, same persisted queue, simulated elapsed time.
        restarted = YdbStore(settings())
        try:
            later = now + timedelta(seconds=LEASE_SECONDS + 1)
            second = pg.claim(later)
            new = PersonalQueue(restarted).claim(later)
            assert second.task == first.task and second.token != first.token and second.attempts == 2
            assert new.task == old.task and new.token != old.token and new.attempts == 2
            fixture = SyntheticResults()
            assert not pg.succeed(first, fixture.public(first.task), later)
            assert not personal.succeed(old, fixture.personal(old.task), later)
            assert pg.succeed(second, fixture.public(second.task), later)
            assert PersonalQueue(restarted).succeed(new, fixture.personal(new.task), later)
            assert row(app, state)["status"] == "succeeded"
        finally:
            restarted.close()


async def test_native_two_workers_same_job_and_retry_after_error(app):
    async with client_for(app) as c:
        state = await enrolled(c)
        await prepare_lk(c, state)
        priority(app, state)
        queue = PersonalQueue(app.state.registration_store)
        other = YdbStore(settings())
        try:
            first, second = await asyncio.gather(
                asyncio.to_thread(queue.claim), asyncio.to_thread(PersonalQueue(other).claim),
            )
            target = UUID(state["user_id"])
            owned = [lease for lease in (first, second) if lease is not None and lease.task.user_id == target]
            assert len(owned) == 1
            lease = owned[0]
            assert queue.fail(lease, "source_unavailable", True)
            pending = row(app, state)
            assert pending["status"] == "retry_wait" and pending["error_code"] == "source_unavailable"
            # Competing worker may claim a different user's task; cannot claim this one twice.
            retry = queue.claim(datetime.now(UTC) + timedelta(seconds=10))
            assert retry.task.user_id == target and retry.attempts == 2
            assert queue.succeed(retry, SyntheticResults().personal(retry.task),
                                 datetime.now(UTC) + timedelta(seconds=10))
        finally:
            other.close()


async def test_native_stale_personal_result_after_lk_change(app):
    async with client_for(app) as c:
        state = await enrolled(c)
        await prepare_lk(c, state)
        priority(app, state)
        queue = PersonalQueue(app.state.registration_store)
        lease = queue.claim()
        assert lease.task.user_id == UUID(state["user_id"])
        update = await body_for(c, state, revision=1)
        assert (await c.put(LK_PATH, json=update, headers=context(state))).status_code == 200
        assert not queue.succeed(lease, SyntheticResults().personal(lease.task))
        fresh = row(app, state)
        assert fresh["account_revision"] == 2 and fresh["status"] == "queued"
        assert (await c.get(LK_PATH, headers=context(state))).json()["verification_status"] == "not_verified"


@pytest.mark.parametrize("committed", [False, True])
async def test_native_unknown_personal_receipt_commit(app, monkeypatch, committed):
    async with client_for(app) as c:
        state = await enrolled(c)
        await prepare_lk(c, state)
        priority(app, state)
        store = app.state.registration_store
        queue = PersonalQueue(store)
        lease = queue.claim()
        result = SyntheticResults().personal(lease.task)
        original = store.commit
        calls = 0

        def uncertain(tx, deadline):
            nonlocal calls
            calls += 1
            if committed:
                original(tx, deadline)
            raise ydb.Undetermined("synthetic receipt acknowledgement lost")

        with monkeypatch.context() as patch:
            patch.setattr(store, "commit", uncertain)
            with pytest.raises(DependencyUnavailable):
                queue.succeed(lease, result)
        assert calls == 1
        assert (row(app, state)["status"] == "succeeded") == committed
        assert (await c.get(LK_PATH, headers=context(state))).json()["verification_status"] == (
            "verified" if committed else "not_verified"
        )
        if not committed:
            assert queue.succeed(lease, result)


@pytest.mark.parametrize("committed", [False, True])
async def test_worker_end_to_end_and_completed_reentry_revocation(app, monkeypatch, committed):
    uid, chat = synthetic_id(), -synthetic_id()
    async with client_for(app) as c:
        state = await enrolled(c, uid)
        await prepare_lk(c, state)
        priority(app, state)
        sources = SyntheticResults()
        worker = BootstrapWorker(PublicQueue(app.state.database), PersonalQueue(app.state.registration_store), sources)
        assert worker.run_once() and worker.run_once()
        assert len(sources.public_calls) == len(sources.personal_calls) == 1
        assert sources.personal_calls[0].user_id == UUID(state["user_id"])
        status = (await c.get(PREP, headers=context(state))).json()
        assert status["shared"]["status"] == status["personal"]["status"] == "succeeded"
        assert status["can_complete"] is False
        # Reuse requires the *materialized* shared data, not a success flag alone.
        with app.state.database.transaction() as session:
            saved = session.execute(text(
                "SELECT payload,revision FROM studgroup_product.public_schedule WHERE group_id=:group"
            ), {"group": UUID(state["academic_group"]["id"])}).one()
        assert json.loads(saved.payload)["lessons"][0]["subject"] == "Synthetic lesson"
        assert sha256(saved.payload.encode()).hexdigest() == saved.revision
        # A later student reuses the already successful shared receipt.
        async with client_for(app) as later:
            same = await enrolled(later, key=state["academic_group"]["group_code"])
            joined = (await later.get(PREP, headers=context(same))).json()
            assert joined["shared"] == status["shared"]
            assert joined["personal"]["status"] == "not_started"
        # The worker must not elevate the first student. Only the independent
        # synthetic entitlement fixture (agent 06 boundary) can enable install.
        def entitlement(repo):
            proof = repo.select("telegram_synthetic_prerequisites", {
                "user_id": state["user_id"], "group_id": state["academic_group"]["id"],
            })[0]
            assert proof["installer_entitled"] is False
            decl, params = repo.parameters("telegram_synthetic_prerequisites", {
                "user_id": state["user_id"], "group_id": state["academic_group"]["id"], "installer_entitled": True,
            })
            repo.rows(f"{decl} UPDATE telegram_synthetic_prerequisites SET installer_entitled=$installer_entitled WHERE user_id=$user_id AND group_id=$group_id;", params)
        app.state.registration_store.run_native(entitlement)
        telegram = app.state.synthetic_telegram
        telegram.set_bot(chat, Member("administrator", can_manage_chat=True))
        telegram.set_member(chat, uid, Member("creator"))
        cid = await candidate(app, c, state, uid, chat, monkeypatch)
        verified = await c.post(TG + "/confirm", json={"candidate_id": cid}, headers=context(state))
        assert verified.status_code == 200 and verified.json()["status"] == "verified", verified.text
        check = (await c.get(PREP, headers=context(state))).json()
        assert check["can_complete"] and check["access_scope"] == "registration"
        assert (await c.get("/registration/state", headers=context(state))).json()["next_step"] == "preparation"
        store = app.state.registration_store
        original = store.commit
        commits = 0

        def uncertain(tx, deadline):
            nonlocal commits
            commits += 1
            if commits == 1:
                return original(tx, deadline)
            if committed:
                original(tx, deadline)
            raise ydb.Undetermined("synthetic final completion acknowledgement lost")

        with monkeypatch.context() as patch:
            patch.setattr(store, "commit", uncertain)
            check_error(await c.post(COMPLETE, json={}, headers=context(state)), 503, "dependency_unavailable")
        assert commits == 2
        recovered = (await c.get("/registration/state", headers=context(state))).json()
        assert recovered["registration_complete"] is committed
        final = await c.post(COMPLETE, json={}, headers=context(state))
        assert final.status_code == 200, final.text
        completed = final.json()
        assert completed["registration_complete"] is True and completed["access_scope"] == "product"
        assert completed["next_step"] == "completed"
        assert (await c.post(COMPLETE, json={}, headers=context(state))).json() == completed
        # New app/driver, fresh Telegram proof: existing completion and receipts
        # survive; no new registration or duplicate queue work.
        restarted = create_app(settings())
        async with restarted.router.lifespan_context(restarted), client_for(restarted) as new:
            resumed = await login(new, launch(uid))
            assert resumed["user_id"] == state["user_id"]
            assert resumed["next_step"] == "completed" and resumed["access_scope"] == "product"
            assert row(restarted, resumed)["attempts"] == 1
            restarted.state.telegram_connection_boundary.for_synthetic_events().changed(
                ChangeEvent("synthetic", uuid4().int % (1 << 64), chat, False, uid)
            )
            blocked = (await new.get("/registration/state", headers=context(resumed))).json()
            assert blocked["registration_complete"] is True and blocked["next_step"] == "completed"
            assert blocked["access_scope"] == "registration"
            check_error(await new.post(COMPLETE, json={}, headers=context(resumed)), 409, "registration_preparation_required")
            assert (await new.delete(LK_PATH, headers=deletion(resumed, 1))).status_code == 200
            assert (await new.get("/registration/state", headers=context(resumed))).json()["registration_complete"] is True


@pytest.mark.parametrize("wrong_group", [False, True])
async def test_invalid_source_receipt_never_confirms_group(app, wrong_group):
    class InvalidResult(SyntheticResults):
        def personal(self, task):
            return PersonalResult(
                "synthetic-personal-v1", str(uuid4()), str(uuid4()),
                uuid4() if wrong_group else task.group_id,
                True, wrong_group, True,
            )

    async with client_for(app) as c:
        state = await enrolled(c)
        await prepare_lk(c, state)
        priority(app, state)
        worker = BootstrapWorker(PublicQueue(app.state.database), PersonalQueue(app.state.registration_store), InvalidResult())
        assert worker.run_once()
        check = (await c.get(PREP, headers=context(state))).json()
        assert check["personal"]["status"] == "failed"
        assert check["personal"]["error_code"] == "invalid_result"
        assert not check["can_complete"]
        assert (await c.get(LK_PATH, headers=context(state))).json()["verification_status"] == "not_verified"


async def test_public_pilot_claim_load_is_scoped_and_exactly_once(app):
    """Twenty-four concurrent claims, eight approved groups, no real source calls."""
    from time import monotonic

    from studgroup_api.storage.academic_group import AcademicGroupCatalog

    catalog = AcademicGroupCatalog(app.state.database)
    groups = [catalog.resolve("ranepa", code(), deadline=monotonic() + 5).id for _ in range(9)]
    allowed = frozenset(groups[:8])
    queue = PublicQueue(app.state.database, allowed_groups=lambda: allowed, require_payload=True)
    claims = await asyncio.gather(*(asyncio.to_thread(queue.claim) for _ in range(24)))
    leases = [lease for lease in claims if lease is not None]
    assert len(leases) == 8 and {lease.task.group_id for lease in leases} == allowed
    assert len({lease.token for lease in leases}) == 8
    for lease in leases:
        result = SyntheticResults().public(lease.task)
        assert queue.succeed(lease, result)
        assert not queue.succeed(lease, result)
        queue.ensure(lease.task.group_id)
        assert queue.snapshot(lease.task.group_id)[0].status == "succeeded"
    assert queue.claim() is None
    assert queue.snapshot(groups[-1])[0].status == "queued"
    empty = PublicQueue(app.state.database, allowed_groups=frozenset, require_payload=True)
    assert empty.claim() is None
