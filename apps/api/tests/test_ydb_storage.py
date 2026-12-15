"""Native YDB integration tests use only the disposable local node."""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from time import monotonic
from uuid import uuid4

import pytest
import ydb
from pydantic import SecretStr
from test_registration_api import check_error, client_for, context, launch, login, payload, settings

from studgroup_api.adapters.telegram_identity import verify_init_data
from studgroup_api.api.registration import COOKIE
from studgroup_api.domain.health import DependencyUnavailable
from studgroup_api.main import create_app
from studgroup_api.storage.ydb import ATTEMPTS, YdbStore
from studgroup_api.storage.ydb_repository import YdbRepository
from studgroup_api.storage.ydb_schema import CHECKSUM, TABLES, VERSION

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


def synthetic_id() -> int:
    return (1 << 51) + int(uuid4().hex[:10], 16)


@pytest.fixture
async def app():
    if not os.getenv("SG_YDB_ENDPOINT"):
        pytest.skip("Set isolated YDB endpoint")
    application = create_app(settings())
    async with application.router.lifespan_context(application):
        yield application


@pytest.mark.parametrize("committed", [False, True])
async def test_ambiguous_commit_does_not_issue_cookie_or_retry(app, monkeypatch, committed):
    store: YdbStore = app.state.registration_store
    user_id = synthetic_id()
    proof = launch(user_id)
    original = store.commit
    attempts = 0

    def uncertain(tx, deadline):
        nonlocal attempts
        attempts += 1
        if committed:
            original(tx, deadline)
        # Controlled loss of commit acknowledgement; a real native transaction
        # was prepared, and in one branch committed before losing the response.
        raise ydb.Undetermined("synthetic commit acknowledgement lost")

    async with client_for(app) as client:
        with monkeypatch.context() as patch:
            patch.setattr(store, "commit", uncertain)
            check_error(await client.post("/auth/telegram", json=payload(proof)), 503, "dependency_unavailable")
        assert attempts == 1
        assert COOKIE not in client.cookies
        row = store.run_native(lambda repo: repo.one("telegram_accounts", user_id))
        assert (row is not None) == committed
        if committed:
            check_error(await client.post("/auth/telegram", json=payload(proof)), 409, "telegram_init_data_replayed")
            recovered = await login(client, launch(user_id))
            assert recovered["user_id"] == row["user_id"]
        else:
            assert (await login(client, proof))["next_step"] == "display_name"


async def test_aborted_retry_and_budget(app, monkeypatch):
    store: YdbStore = app.state.registration_store
    original = store.commit
    calls = 0

    def abort_once(tx, deadline):
        nonlocal calls
        calls += 1
        if calls == 1:
            tx.rollback()
            raise ydb.Aborted("synthetic confirmed abort")
        original(tx, deadline)

    async with client_for(app) as client:
        with monkeypatch.context() as patch:
            patch.setattr(store, "commit", abort_once)
            state = await login(client, launch(synthetic_id()))
        assert calls == 2
        assert state["next_step"] == "display_name"

    calls = 0
    def abort_all(tx, deadline):
        nonlocal calls
        calls += 1
        tx.rollback()
        raise ydb.Aborted("synthetic confirmed abort")

    user_id = synthetic_id()
    async with client_for(app) as client:
        with monkeypatch.context() as patch:
            patch.setattr(store, "commit", abort_all)
            check_error(await client.post("/auth/telegram", json=payload(launch(user_id))), 503, "dependency_unavailable")
        assert calls == ATTEMPTS
        assert store.run_native(lambda repo: repo.one("telegram_accounts", user_id)) is None


async def test_independent_pools_same_proof_and_identity(app):
    other = create_app(settings())
    user_id = synthetic_id()
    proof = launch(user_id)
    async with other.router.lifespan_context(other), client_for(app) as a, client_for(other) as b:
        first = await asyncio.gather(
            a.post("/auth/telegram", json=payload(proof)),
            b.post("/auth/telegram", json=payload(proof)),
        )
        assert sorted(r.status_code for r in first) == [200, 409]
        second = await asyncio.gather(
            a.post("/auth/telegram", json=payload(launch(user_id))),
            b.post("/auth/telegram", json=payload(launch(user_id))),
        )
        assert all(r.status_code == 200 for r in second)
        assert second[0].json()["user_id"] == second[1].json()["user_id"]
        uid = second[0].json()["user_id"]
        store: YdbStore = app.state.registration_store
        assert len(store.run_native(lambda repo: repo.select("auth_sessions", {"user_id": uid}))) == 3


async def test_replay_survives_driver_restart_and_unicode(app):
    uid = synthetic_id()
    proof = launch(uid)
    async with client_for(app) as client:
        state = await login(client, proof)
        saved = await client.put("/registration/profile", json={"display_name": "  Ёж 🐈 李  "}, headers=context(state))
        assert saved.status_code == 200
        assert saved.json()["display_name"] == "Ёж 🐈 李"
        assert (await client.delete("/auth/session", headers=context(state))).status_code == 200
    # Fresh application/driver/pool on the same isolated YDB.
    restarted = create_app(settings())
    async with restarted.router.lifespan_context(restarted), client_for(restarted) as client:
        check_error(await client.post("/auth/telegram", json=payload(proof)), 409, "telegram_init_data_replayed")
        restored = await login(client, launch(uid))
        assert restored["user_id"] == state["user_id"]
        assert restored["display_name"] == "Ёж 🐈 李"


async def test_corrupt_guard_never_authorizes(app):
    store: YdbStore = app.state.registration_store
    user_id = synthetic_id()
    async with client_for(app) as client:
        state = await login(client, launch(user_id))
        def corrupt(repo: YdbRepository):
            auth = repo.one("auth_sessions", state["registration_session_id"])
            assert auth is not None
            decl, params = repo.parameters("consumed_proofs", {"proof_digest": auth["proof_digest"], "session_id": str(uuid4())})
            repo.rows(decl + " UPDATE consumed_proofs SET session_id=$session_id WHERE proof_digest=$proof_digest;", params)
        store.run_native(corrupt)
        check_error(await client.get("/registration/state", headers=context(state)), 500, "internal_error")
        check_error(await client.put("/registration/profile", json={"display_name": "Not stored"}, headers=context(state)), 500, "internal_error")
        check_error(await client.delete("/auth/session", headers=context(state)), 500, "internal_error")


async def test_token_collision_does_not_overwrite(app, monkeypatch):
    from studgroup_api.application import registration

    fixed = "a" * 43
    user_a, user_b = synthetic_id(), synthetic_id()
    with monkeypatch.context() as patch:
        patch.setattr(registration, "token_urlsafe", lambda _: fixed)
        async with client_for(app) as a, client_for(app) as b:
            original = await login(a, launch(user_a))
            proof = launch(user_b)
            check_error(await b.post("/auth/telegram", json=payload(proof)), 503, "dependency_unavailable")
            assert COOKIE not in b.cookies
            assert (await a.get("/registration/state", headers=context(original))).json() == original
    store: YdbStore = app.state.registration_store
    assert store.run_native(lambda repo: repo.one("telegram_accounts", user_b)) is None
    async with client_for(app) as b:
        assert (await login(b, proof))["user_id"] != original["user_id"]


async def test_proof_expired_on_retry(app, monkeypatch):
    from studgroup_api.application import registration

    store: YdbStore = app.state.registration_store
    uid = synthetic_id()
    raw = launch(uid)
    proof = verify_init_data(raw, settings().registration_test_signing_key.get_secret_value(), datetime.now(UTC))
    clock = [proof.auth_date]
    original = store.commit

    def abort_and_advance(tx, deadline):
        tx.rollback()
        clock[0] = proof.valid_until + timedelta(seconds=1)
        raise ydb.Aborted("synthetic abort")

    with monkeypatch.context() as patch:
        patch.setattr(registration, "utc_now", lambda: clock[0])
        patch.setattr(store, "commit", abort_and_advance)
        async with client_for(app) as client:
            check_error(await client.post("/auth/telegram", json=payload(raw)), 401, "telegram_init_data_expired")
    assert store.commit == original
    assert store.run_native(lambda repo: repo.one("telegram_accounts", uid)) is None


async def test_schema_idempotence_and_version_drift(app):
    store: YdbStore = app.state.registration_store
    assert len(TABLES) == 25
    assert TABLES["telegram_onboarding"].keys == ("user_id",)
    assert TABLES["client_enrollment"].keys == ("user_id",)
    store.migrate()
    store.check()
    original = store.run_native(lambda repo: repo.one("schema_migrations", VERSION))
    assert original is not None and original["checksum"] == CHECKSUM
    store.migrate()
    assert store.run_native(lambda repo: repo.one("schema_migrations", VERSION)) == original

    def change_checksum(value):
        def mutate(repo: YdbRepository):
            decl, params = repo.parameters("schema_migrations", {"version": VERSION, "checksum": value})
            repo.rows(decl + " UPDATE schema_migrations SET checksum=$checksum WHERE version=$version;", params)
        store.run_native(mutate)
    try:
        change_checksum("synthetic-drift")
        with pytest.raises(DependencyUnavailable):
            store.check()
        async with client_for(app) as client:
            assert (await client.get("/healthz")).status_code == 200
            assert (await client.get("/readyz")).status_code == 503
            check_error(await client.post("/auth/telegram", json=payload(launch(synthetic_id()))), 503, "dependency_unavailable")
    finally:
        change_checksum(CHECKSUM)
    store.check()


@pytest.mark.parametrize("pg_up,ydb_up", [(True, True), (False, True), (True, False), (False, False)])
async def test_readiness_matrix(pg_up, ydb_up):
    if not os.getenv("SG_DATABASE_URL") or not os.getenv("SG_YDB_ENDPOINT"):
        pytest.skip("Set both isolated databases")
    configured = settings(enabled=False).model_copy(update={
        "database_url": SecretStr(os.environ["SG_DATABASE_URL"] if pg_up else "postgresql+psycopg://studgroup@127.0.0.1:1/studgroup_test"),
        "ydb_endpoint": os.environ["SG_YDB_ENDPOINT"] if ydb_up else "grpc://127.0.0.1:1",
    })
    application = create_app(configured)
    async with application.router.lifespan_context(application), client_for(application) as client:
        assert (await client.get("/healthz")).json() == {"status": "ok"}
        response = await client.get("/readyz")
        assert response.status_code == (200 if pg_up and ydb_up else 503)
        if response.status_code == 503:
            assert response.json()["error"]["code"] == "dependency_unavailable"


async def test_registration_never_uses_postgres(app, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Registration must not use PostgreSQL")
    with monkeypatch.context() as patch:
        patch.setattr(app.state.database, "transaction", forbidden)
        patch.setattr(app.state.database, "check", forbidden)
        async with client_for(app) as client:
            state = await login(client, launch(synthetic_id()))
            assert (await client.put("/registration/profile", json={"display_name": "Synthetic YDB only"}, headers=context(state))).status_code == 200
            assert (await client.get("/registration/state", headers=context(state))).status_code == 200
            assert (await client.delete("/auth/session", headers=context(state))).status_code == 200


async def test_staging_reset_in_disposable_ydb_preserves_schema(app):
    from studgroup_api.staging_reset import clear_accounts

    store = app.state.registration_store
    user = synthetic_id()
    async with client_for(app) as client:
        await login(client, launch(user))
    now = datetime.now(UTC)
    with pytest.raises(RuntimeError, match="Account set changed"):
        store.transaction_once(lambda repo: clear_accounts(repo, now - timedelta(days=1), now), monotonic() + 30)
    assert store.run_native(lambda repo: repo.one("telegram_accounts", user))
    with pytest.raises(RuntimeError, match="proofs"):
        store.transaction_once(lambda repo: clear_accounts(repo, now, now + timedelta(seconds=1)), monotonic() + 30)
    # Exercise all DELETE statements in the isolated test DB without committing.
    class Rollback(Exception):
        pass

    def exercise(repo):
        assert clear_accounts(repo, now, now + timedelta(days=1)) > 0
        raise Rollback

    with pytest.raises(Rollback):
        store.transaction_once(exercise, monotonic() + 45)
    store.run_native(store.check_version)
    assert store.run_native(lambda repo: repo.one("telegram_accounts", user))
