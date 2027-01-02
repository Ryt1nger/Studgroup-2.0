"""Only a disposable CI harness. No public fixture endpoint or live source.

Use the actual gateway, API, worker, native YDB and PG. Fixture authority is
injected in this test process, restricted to two known synthetic identities
and their one explicitly named group. Never mount this file in deployment.
"""
import asyncio
import json
import os
import re
import secrets
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy import text
from staging_gateway import create_gateway

from studgroup_api.application.bootstrap_worker import BootstrapWorker
from studgroup_api.domain.bootstrap import PersonalResult, PublicResult
from studgroup_api.domain.telegram_connection import Member, StartEvent
from studgroup_api.storage.bootstrap_pg import PublicQueue
from studgroup_api.storage.bootstrap_ydb import PersonalQueue


def create_native_gateway():
    if (
        os.environ.get("SG_ENVIRONMENT") != "test"
        or os.environ.get("SG_REGISTRATION_TEST_ENABLED") != "true"
        or os.environ.get("SG_REGISTRATION_TEST_ORIGIN") != "https://studgroup.test:8443"
        or not os.environ.get("SG_REGISTRATION_TEST_SIGNING_KEY", "").startswith("synthetic-")
        or not os.environ.get("SG_REGISTRATION_TEST_LK_KEYRING")
        or os.environ.get("SG_NATIVE_E2E") != "synthetic-only"
        or os.environ.get("SG_YDB_ENDPOINT") != "grpc://ydb:2136"
        or os.environ.get("SG_DATABASE_URL") != "postgresql+psycopg://studgroup@db:5432/studgroup_test"
    ):
        raise RuntimeError("Disposable synthetic native gateway required")
    first = int(os.environ["SG_NATIVE_FIRST"])
    later = int(os.environ["SG_NATIVE_LATER"])
    group_code = os.environ["SG_NATIVE_GROUP"]
    if not (2**50 <= first < 2**51 and 2**50 <= later < 2**51 and first != later):
        raise RuntimeError("Synthetic identities required")
    if not re.fullmatch(r"E2E-[0-9A-F]{12}", group_code):
        raise RuntimeError("Synthetic group required")
    chat = -first
    gateway = create_gateway()
    api = gateway.routes[0].app
    original = gateway.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app):
        async with original(app):
            store = api.state.registration_store
            db = api.state.database
            boundary = api.state.telegram_connection_boundary
            telegram = api.state.synthetic_telegram
            token = secrets.token_urlsafe(32)
            boundary.token_factory = lambda: token
            telegram.set_bot(chat, Member("administrator", can_manage_chat=True))
            telegram.set_member(chat, first, Member("creator"))
            telegram.set_member(chat, later, Member("member"))
            event = StartEvent("synthetic", uuid4().int % (1 << 64), token, first, chat, "supergroup", "Учебная группа • TEST")
            allowed_users = set()
            group_id = None
            event_delivered = False

            class Sources:
                def public(self, task):
                    assert task.group_id == group_id and task.group_code == group_code
                    start = datetime.now(UTC).date()
                    payload = json.dumps({
                        "source": "public", "group": str(task.group_id), "code": task.group_code,
                        "confirmed": True, "period": [start.isoformat(), (start + timedelta(days=6)).isoformat()],
                        "lessons": [{"day": start.isoformat(), "starts": "09:00", "ends": "10:30",
                                     "subject": "Synthetic lesson", "cancelled": False}],
                    }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                    return PublicResult(sha256(payload.encode()).hexdigest(), payload)

                def personal(self, task):
                    assert task.user_id in allowed_users and task.group_id == group_id
                    return PersonalResult(
                        "synthetic-e2e-personal-v1", str(uuid4()), str(uuid4()),
                        task.group_id, True, True, True,
                    )

            worker = BootstrapWorker(PublicQueue(db), PersonalQueue(store), Sources())

            def identities(repo):
                # Lookup only the two test-owned accounts. No user creation.
                result = []
                for uid in (first, later):
                    account = repo.one("telegram_accounts", uid)
                    if account is None:
                        continue
                    user = UUID(account["user_id"])
                    selection = repo.get_group_selection(user)
                    if selection is None:
                        continue
                    if selection.group.group_code != group_code:
                        raise RuntimeError("Unexpected synthetic group")
                    job = repo.one("personal_bootstrap_jobs", str(user))
                    if job is not None and job["status"] in ("queued", "retry_wait"):
                        # Test-local priority isolates this test's jobs from
                        # earlier regression fixtures in the disposable DB.
                        decl, params = repo.parameters("personal_bootstrap_jobs", {
                            "user_id": str(user), "priority": 2147483647,
                        })
                        repo.rows(f"{decl} UPDATE personal_bootstrap_jobs SET priority=$priority WHERE user_id=$user_id;", params)
                    result.append((uid, user, selection.group.id, job and job["status"]))
                return result

            def tick():
                nonlocal group_id, event_delivered
                records = store.run_native(identities)
                if not records:
                    return
                for _, user, selected, _ in records:
                    if group_id is not None and selected != group_id:
                        raise RuntimeError("Unexpected fixture group identity")
                    group_id = selected
                    allowed_users.add(user)
                with db.transaction() as session:
                    status = session.execute(text(
                        "SELECT status FROM studgroup_product.public_bootstrap_jobs WHERE group_id=:group"
                    ), {"group": group_id}).scalar_one_or_none()
                    if status in ("queued", "retry_wait"):
                        session.execute(text(
                            "UPDATE studgroup_product.public_bootstrap_jobs SET priority=2147483647 WHERE group_id=:group"
                        ), {"group": group_id})
                # Invoke the existing worker's respective native queue path
                # only while one of our explicitly scoped jobs is pending.
                if status in ("queued", "retry_wait"):
                    worker.run_public()
                if any(status in ("queued", "retry_wait") for _, _, _, status in records):
                    worker.run_personal()

                def grant(repo):
                    account = repo.one("telegram_accounts", first)
                    if account is None:
                        return False
                    uid = account["user_id"]
                    proof = repo.select("telegram_synthetic_prerequisites", {
                        "user_id": uid, "group_id": str(group_id),
                    })
                    if len(proof) != 1:
                        return False
                    if not proof[0]["installer_entitled"]:
                        # Independent fixture entitlement, never derived from
                        # first-join or asserted by the browser.
                        decl, params = repo.parameters("telegram_synthetic_prerequisites", {
                            "user_id": uid, "group_id": str(group_id), "installer_entitled": True,
                        })
                        repo.rows(f"{decl} UPDATE telegram_synthetic_prerequisites SET installer_entitled=$installer_entitled WHERE user_id=$user_id AND group_id=$group_id;", params)
                    return True

                if not event_delivered and store.run_native(grant):
                    event_delivered = boundary.for_synthetic_events().start(event)

            stop = asyncio.Event()
            async def run_fixture():
                while not stop.is_set():
                    await asyncio.to_thread(tick)
                    try:
                        await asyncio.wait_for(stop.wait(), timeout=0.8)
                    except TimeoutError:
                        pass

            task = asyncio.create_task(run_fixture())
            try:
                yield
            finally:
                stop.set()
                await task

    gateway.router.lifespan_context = lifespan
    return gateway
