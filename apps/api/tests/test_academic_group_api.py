"""Real isolated PG and YDB tests for the two-commit selection workflow."""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
import ydb
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from test_registration_api import check_error, client_for, context, launch, login, payload, settings
from test_ydb_storage import synthetic_id

from studgroup_api.api.registration import COOKIE
from studgroup_api.application.registration import RegistrationService
from studgroup_api.domain.health import DependencyUnavailable
from studgroup_api.main import create_app
from studgroup_api.storage.academic_group import AcademicGroupCatalog
from studgroup_api.storage.academic_group_models import AcademicGroupRow, InstitutionRow
from studgroup_api.storage.ydb_repository import YdbRepository

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
PATH = "/registration/academic-group"


@pytest.fixture
async def app() -> AsyncIterator:
    if not os.getenv("SG_YDB_ENDPOINT") or not os.getenv("SG_DATABASE_URL"):
        pytest.skip("Set both isolated databases")
    api = create_app(settings())
    async with api.router.lifespan_context(api):
        yield api


def code() -> str:
    return "TEST-" + uuid4().hex[:16].upper()


def choice(group_code, institution="ranepa"):
    return {"institution_id": institution, "group_code": group_code}


async def named(client, telegram_id=None):
    state = await login(client, launch(telegram_id or synthetic_id()))
    if state["display_name"] is None:
        response = await client.put("/registration/profile", json={"display_name": "Synthetic student"}, headers=context(state))
        assert response.status_code == 200
        state = response.json()
    return state


async def choose(client, state, group_code):
    return await client.put(PATH, json=choice(group_code), headers=context(state))


def shared_row(app, group_code):
    with app.state.database.transaction() as session:
        return session.scalar(select(AcademicGroupRow).where(
            AcademicGroupRow.institution_id == "ranepa",
            AcademicGroupRow.normalized_group_code == group_code,
        ))


async def test_directory_selection_restore_and_name_monotonicity(app, monkeypatch):
    uid, key = synthetic_id(), code()
    async with client_for(app) as c:
        check_error(await c.get("/registration/institutions"), 401, "session_invalid")
        initial = await login(c, launch(uid))
        assert initial["academic_group"] is None
        directory = await c.get("/registration/institutions", headers=context(initial))
        assert directory.status_code == 200
        assert directory.json() == {"institutions": [{"id": "ranepa", "name": "РАНХиГС"}]}
        assert directory.headers["Cache-Control"] == "no-store"
        check_error(await choose(c, initial, key), 409, "registration_step_conflict")
        assert shared_row(app, key) is None
        s = await named(c, uid)
        response = await choose(c, s, "  " + key.lower() + "  ")
        assert response.status_code == 200, response.text
        assert response.headers["Cache-Control"] == "no-store"
        assert "set-cookie" not in response.headers
        saved = response.json()
        assert saved["next_step"] == "university_account"
        assert saved["academic_group"]["group_code"] == key
        assert saved["registration_complete"] is False and saved["access_scope"] == "registration"
        row = shared_row(app, key)
        assert row.status == "pending_chat_connection"
        assert str(row.id) == saved["academic_group"]["id"]
        store = app.state.registration_store
        service = RegistrationService(store, settings().registration_test_signing_key.get_secret_value())
        token = c.cookies[COOKIE]
        auth, selection = store.run_transaction(lambda repo: service.require_active_group(
            repo, token, saved["registration_session_id"],
        ))
        assert str(auth.user_id) == saved["user_id"] and selection.version == 1
        assert str(selection.group.id) == str(row.id)

        def forbidden(*args, **kwargs):
            raise AssertionError("Confirmed selection must not require PG")
        with monkeypatch.context() as patch:
            patch.setattr(app.state.database, "transaction", forbidden)
            assert (await choose(c, saved, key.lower())).json() == saved
            assert (await c.get("/registration/state", headers=context(saved))).json() == saved
            check_error(await choose(c, saved, code()), 409, "registration_step_conflict")
        edited = await c.put("/registration/profile", json={"display_name": "Synthetic edited"}, headers=context(saved))
        assert edited.status_code == 200
        assert edited.json()["next_step"] == "university_account"
        assert edited.json()["academic_group"] == saved["academic_group"]
        selected_again = store.run_transaction(lambda repo: repo.get_group_selection(UUID(saved["user_id"])))
        assert selected_again == selection
        assert (await c.delete("/auth/session", headers=context(saved))).status_code == 200
    other = create_app(settings())
    async with other.router.lifespan_context(other), client_for(other) as c:
        resumed = await login(c, launch(uid))
        assert resumed["user_id"] == saved["user_id"]
        assert resumed["academic_group"] == saved["academic_group"]
        assert resumed["next_step"] == "university_account"


async def test_invalid_requests_context_and_no_pg_before_admission(app, monkeypatch, caplog):
    marker = code()
    async with client_for(app) as c:
        s = await named(c)
        def forbidden(*args, **kwargs):
            raise AssertionError("PG called before valid admission")
        with monkeypatch.context() as patch:
            patch.setattr(app.state.database, "transaction", forbidden)
            check_error(await c.put(PATH, json=choice(marker)), 409, "session_context_mismatch")
            check_error(await c.put(PATH, json=choice(marker), headers={
                **context(s), "X-Registration-Session-ID": str(uuid4()),
            }), 409, "session_context_mismatch")
            check_error(await c.put(PATH, json=choice(marker + "\n"), headers=context(s)), 422, "academic_group_code_invalid")
            check_error(await c.put(PATH, json=choice(marker, "RANEPA"), headers=context(s)), 422, "institution_not_supported")
            check_error(await c.put(PATH, json={**choice(marker), "user_id": s["user_id"]}, headers=context(s)), 422, "validation_error")
            check_error(await c.put(PATH, json=choice(123), headers=context(s)), 422, "validation_error")
            check_error(await c.put(PATH, json=choice(marker), headers={**context(s), "Origin": "https://evil.test"}), 403, "origin_not_allowed")
            check_error(await c.put(PATH + "/", json=choice(marker), headers=context(s)), 404, "not_found")
        check_error(await c.put(PATH, json=choice(marker, "unknown"), headers=context(s)), 422, "institution_not_supported")
        assert shared_row(app, marker) is None
        assert (await c.get("/registration/state", headers=context(s))).json() == s
        assert marker not in caplog.text
        assert s["user_id"] not in caplog.text


@pytest.mark.parametrize("same_user,same_key", [(False, True), (True, True), (True, False)])
async def test_concurrent_create_and_select(app, same_user, same_key):
    uid = synthetic_id()
    other = create_app(settings())
    first_key = code()
    second_key = first_key if same_key else code()
    async with other.router.lifespan_context(other), client_for(app) as a, client_for(other) as b:
        sa = await named(a, uid)
        sb = await named(b, uid if same_user else synthetic_id())
        first, second = await asyncio.gather(choose(a, sa, first_key), choose(b, sb, second_key))
        if same_key:
            assert first.status_code == second.status_code == 200, (first.text, second.text)
            assert first.json()["academic_group"] == second.json()["academic_group"]
        else:
            assert sorted([first.status_code, second.status_code]) == [200, 409], (first.text, second.text)
            loser = first if first.status_code == 409 else second
            check_error(loser, 409, "registration_step_conflict")
        first_state = (await a.get("/registration/state", headers=context(sa))).json()
        second_state = (await b.get("/registration/state", headers=context(sb))).json()
        assert first_state["academic_group"] == second_state["academic_group"]
        assert first_state["access_scope"] == second_state["access_scope"] == "registration"
        store = app.state.registration_store
        for state in (sa, sb):
            assert len(store.run_native(lambda repo, uid=state["user_id"]: repo.select(
                "registration_academic_groups", {"user_id": uid},
            ))) == 1
        with app.state.database.transaction() as session:
            rows = session.scalars(select(AcademicGroupRow).where(
                AcademicGroupRow.normalized_group_code == first_state["academic_group"]["group_code"],
            )).all()
            assert len(rows) == 1
            assert rows[0].status == "pending_chat_connection"


async def test_existing_group_status_and_disabled_institution(app):
    active_key, archived_key = code(), code()
    disabled = "disabled-" + uuid4().hex[:10]
    with app.state.database.transaction() as session:
        session.add(InstitutionRow(id=disabled, name="Synthetic disabled", is_enabled=False))
        session.add_all([
            AcademicGroupRow(id=uuid4(), institution_id="ranepa", normalized_group_code=active_key, status="active"),
            AcademicGroupRow(id=uuid4(), institution_id="ranepa", normalized_group_code=archived_key, status="archived"),
        ])
    old = shared_row(app, active_key)
    async with client_for(app) as c:
        s = await named(c)
        assert (await c.get("/registration/institutions", headers=context(s))).json() == {
            "institutions": [{"id": "ranepa", "name": "РАНХиГС"}],
        }
        check_error(await c.put(PATH, json=choice(code(), disabled), headers=context(s)), 422, "institution_not_supported")
        check_error(await choose(c, s, archived_key), 409, "academic_group_unavailable")
        result = await choose(c, s, active_key)
        assert result.status_code == 200
        assert result.json()["academic_group"]["id"] == str(old.id)
        assert result.json()["registration_complete"] is False
        current = shared_row(app, active_key)
        assert current.status == "active" and current.created_at == old.created_at


@pytest.mark.parametrize("committed", [False, True])
async def test_pg_unknown_commit_and_retry(app, monkeypatch, committed):
    key = code()
    original = app.state.database.transaction
    calls = 0

    @contextmanager
    def uncertain():
        nonlocal calls
        calls += 1
        with original() as session:
            yield session
            if not committed:
                raise OperationalError("synthetic", {}, RuntimeError("synthetic PG commit lost"))
        raise OperationalError("synthetic", {}, RuntimeError("synthetic PG commit lost"))

    async with client_for(app) as c:
        s = await named(c)
        with monkeypatch.context() as patch:
            patch.setattr(app.state.database, "transaction", uncertain)
            check_error(await choose(c, s, key), 503, "dependency_unavailable")
        assert calls == 1
        assert (await c.get("/registration/state", headers=context(s))).json() == s
        existing = shared_row(app, key)
        assert (existing is not None) == committed
        result = await choose(c, s, key)
        assert result.status_code == 200
        if committed:
            assert result.json()["academic_group"]["id"] == str(existing.id)


@pytest.mark.parametrize("committed", [False, True])
async def test_ydb_unknown_commit_after_pg_and_retry(app, monkeypatch, committed):
    key = code()
    store = app.state.registration_store
    original = store.commit
    attempts = 0

    def uncertain(tx, deadline):
        nonlocal attempts
        attempts += 1
        if attempts == 1:  # admission only
            return original(tx, deadline)
        if committed:
            original(tx, deadline)
        raise ydb.Undetermined("synthetic selection commit acknowledgement lost")

    async with client_for(app) as c:
        s = await named(c)
        token = c.cookies[COOKIE]
        with monkeypatch.context() as patch:
            patch.setattr(store, "commit", uncertain)
            check_error(await choose(c, s, key), 503, "dependency_unavailable")
        assert attempts == 2
        assert c.cookies[COOKIE] == token
        group = shared_row(app, key)
        assert group is not None
        restored = (await c.get("/registration/state", headers=context(s))).json()
        assert (restored["academic_group"] is not None) == committed
        result = await choose(c, s, key)
        assert result.status_code == 200
        assert result.json()["academic_group"]["id"] == str(group.id)


async def test_failure_after_pg_and_atomic_partial_selection_rollback(app, monkeypatch):
    key = code()
    original = YdbRepository.update

    def fail_progress(self, table, values):
        if table == "registration_sessions" and values.get("next_step") == "university_account":
            raise DependencyUnavailable()
        return original(self, table, values)

    async with client_for(app) as c:
        s = await named(c)
        with monkeypatch.context() as patch:
            patch.setattr(YdbRepository, "update", fail_progress)
            check_error(await choose(c, s, key), 503, "dependency_unavailable")
        group = shared_row(app, key)
        assert group is not None
        assert app.state.registration_store.run_native(
            lambda repo: repo.one("registration_academic_groups", s["user_id"]),
        ) is None
        assert (await c.get("/registration/state", headers=context(s))).json() == s
        result = await choose(c, s, key)
        assert result.status_code == 200 and result.json()["academic_group"]["id"] == str(group.id)


async def test_revocation_between_store_commits(app, monkeypatch):
    key = code()
    original = AcademicGroupCatalog.resolve
    store = app.state.registration_store
    async with client_for(app) as c:
        s = await named(c)
        def resolve_and_revoke(self, institution_id, group_code, *, deadline):
            group = original(self, institution_id, group_code, deadline=deadline)
            store.run_transaction(lambda repo: repo.revoke_session(
                UUID(s["registration_session_id"]), datetime.now(UTC),
            ))
            return group
        with monkeypatch.context() as patch:
            patch.setattr(AcademicGroupCatalog, "resolve", resolve_and_revoke)
            check_error(await choose(c, s, key), 401, "session_invalid")
        assert shared_row(app, key) is not None
        assert store.run_native(lambda repo: repo.one("registration_academic_groups", s["user_id"])) is None


async def test_old_ledger_checksum_blocks_runtime_and_migration(app):
    store = app.state.registration_store
    old = store.run_native(lambda repo: repo.one("schema_migrations", 1))
    def checksum(value):
        def mutate(repo):
            decl, params = repo.parameters("schema_migrations", {"version": 1, "checksum": value})
            repo.rows(decl + " UPDATE schema_migrations SET checksum=$checksum WHERE version=$version;", params)
        store.run_native(mutate)
    try:
        checksum("synthetic-old-drift")
        with pytest.raises(RuntimeError):
            store.migrate()
        async with client_for(app) as c:
            assert (await c.get("/healthz")).status_code == 200
            assert (await c.get("/readyz")).status_code == 503
            check_error(await c.post("/auth/telegram", json=payload(launch(synthetic_id()))), 503, "dependency_unavailable")
    finally:
        checksum(old["checksum"])
    store.check()


async def test_pg_has_only_catalog_no_personal_columns(app):
    with app.state.database.transaction() as session:
        columns = session.execute(text(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema='studgroup_product'"
        )).all()
        # Keep the original strict catalog/PII invariant; v3 extends it with
        # exact shared-only Telegram metadata, never personal membership.
        allowed = {
            "institutions": {"id", "name", "is_enabled"},
            "academic_groups": {"id", "institution_id", "normalized_group_code", "status", "created_at"},
            "telegram_chat_observations": {"chat_id", "epoch"},
            "telegram_group_connections": {
                "group_id", "chat_id", "operation_id", "binding_revision", "installation", "verified_at",
            },
            "telegram_applied_events": {"operation_id", "chat_id", "installation"},
            "telegram_binding_rejections": {"operation_id", "group_id", "chat_id", "reason"},
            "public_schedule": {"group_id", "period", "revision", "payload", "observed_at"},
            "public_bootstrap_jobs": {
                "group_id", "status", "stage", "attempts", "priority", "available_at", "lease_until",
                "lease_token", "error_code", "data_revision", "updated_at",
            },
        }
        assert {row.table_name for row in columns} == set(allowed)
        for table, names in allowed.items():
            assert {row.column_name for row in columns if row.table_name == table} == names
        assert not session.execute(text(
            "SELECT EXISTS (SELECT 1 FROM pg_namespace n, "
            "LATERAL aclexplode(n.nspacl) a WHERE n.nspname='studgroup_product' "
            "AND a.grantee=0 AND a.privilege_type='USAGE')"
        )).scalar_one()


async def test_client_can_correct_group_before_connecting_bot(app, monkeypatch):
    from studgroup_api.application.academic_group import AcademicGroupService

    store = app.state.registration_store
    monkeypatch.setattr(store, "consent_version", None)
    service = RegistrationService(store, settings().registration_test_signing_key.get_secret_value(), consent_version=None)
    groups = AcademicGroupService(service, AcademicGroupCatalog(app.state.database))
    first, token = service.authenticate(launch(synthetic_id()), None, False, None, None)
    ctx = str(first.registration_session_id)
    assert token is not None
    service.save_profile(token, ctx, "Synthetic correction")
    old = groups.save(token, ctx, "ranepa", code())
    updated = groups.save(token, ctx, "ranepa", code())
    assert updated.user_id == old.user_id
    assert updated.academic_group != old.academic_group
    assert updated.next_step == "university_account"
    selection = store.run_transaction(lambda repo: repo.get_group_selection(updated.user_id))
    assert selection.version == 2
    assert selection.group == updated.academic_group
    assert service.state(token, ctx) == updated


async def test_client_edit_preserves_private_scan_and_fences_old_membership(app, monkeypatch, request):
    from test_registration_api import TEST_LK_KEYRING

    from studgroup_api.adapters.university_account_crypto import ClientKeyProvider, EnvelopeCipher
    from studgroup_api.application.academic_group import AcademicGroupService
    from studgroup_api.application.university_account import (
        RegistrationAccountStore,
        UniversityAccountService,
    )
    from studgroup_api.domain.bootstrap import PersonalResult
    from studgroup_api.domain.university_account import (
        AccountError,
        AuthorizedContext,
        ConsentInput,
        Credentials,
        SessionProof,
    )
    from studgroup_api.storage.bootstrap_pg import PublicQueue
    from studgroup_api.storage.bootstrap_ydb import PersonalQueue, ensure_personal

    store = app.state.registration_store
    monkeypatch.setattr(store, "consent_version", None)
    service = RegistrationService(store, settings().registration_test_signing_key.get_secret_value(), consent_version=None)
    cipher = EnvelopeCipher(ClientKeyProvider(TEST_LK_KEYRING.get_secret_value(), environment="staging"))
    groups = AcademicGroupService(service, AcademicGroupCatalog(app.state.database), cipher)
    lk = UniversityAccountService(RegistrationAccountStore(service), cipher, environment="staging", enabled=True)
    initial, token = service.authenticate(launch(synthetic_id()), None, False, None, None)
    sid = initial.registration_session_id
    uid = initial.user_id
    proof = SessionProof(token, sid)
    service.save_profile(token, str(sid), "Synthetic")
    first = groups.save(token, str(sid), "ranepa", code())
    consents = tuple(ConsentInput(d.purpose, d.version, d.digest, True) for d in lk.documents(proof))
    credentials = Credentials("test-only", "only-for-local-tests")
    lk.save(proof, credentials, consents, 0, uuid4())

    # Other tests use a shared disposable queue with the synthetic consent policy.
    # Never leave this client-mode job for their competing workers to claim.
    def remove_client_job(repo):
        decl, params = repo.parameters("personal_bootstrap_jobs", {"user_id": str(uid)})
        repo.rows(decl + " DELETE FROM personal_bootstrap_jobs WHERE user_id=$user_id;", params)

    request.addfinalizer(lambda: store.run_native(remove_client_job))

    def job():
        return store.run_native(lambda repo: repo.one("personal_bootstrap_jobs", str(uid)))

    def prepare(repo):
        decl, params = repo.parameters("personal_bootstrap_jobs", {"user_id": str(uid), "priority": 900000})
        repo.rows(decl + " UPDATE personal_bootstrap_jobs SET priority=$priority WHERE user_id=$user_id;", params)
        repo.insert("telegram_onboarding", {
            "user_id": str(uid), "group_id": str(first.academic_group.id), "selection_revision": 1,
            "account_revision": 1, "bot_namespace": "telegram:test", "session_id": str(sid),
            "attempt_id": str(uuid4()), "token_digest": bytes(32), "expires_at": datetime.now(UTC),
            "chat_id": 0, "label": "", "confirmed": False, "checked_at": datetime.now(UTC),
        })

    store.run_native(prepare)
    queue = PersonalQueue(store)
    lease = queue.claim()
    assert lease and lease.task.user_id == uid
    before = job()
    groups.save(token, str(sid), "ranepa", first.academic_group.group_code)
    assert job() == before
    second = groups.save(token, str(sid), "ranepa", code())
    assert second.next_step == "bot_connection"
    assert second.academic_group != first.academic_group
    assert store.run_native(lambda repo: repo.one("telegram_onboarding", str(uid))) is None
    store.run_native(lambda repo: ensure_personal(repo, uid, datetime.now(UTC)))
    after = job()
    assert after["group_id"] == str(second.academic_group.id)
    for key in ("account_revision", "status", "attempts", "lease_token", "available_at"):
        assert after[key] == before[key]
    new_context = AuthorizedContext(uid, "ranepa", sid, second.academic_group.id, 2)
    envelope = store.run_native(lambda repo: repo.university_account_envelope(new_context, 1))
    assert cipher.open(envelope, new_context, 1) == credentials
    with pytest.raises(AccountError):
        cipher.open(envelope, AuthorizedContext(uid, "ranepa", sid, first.academic_group.id, 1), 1)
    assert queue.persisting(lease)
    result = PersonalResult("test-data", "test-verification", "old-proof", first.academic_group.id, True, True, True)
    assert queue.succeed(lease, result)
    assert job()["enrollment_revision"] == ""
    public = PublicQueue(app.state.database)
    snapshot = public.snapshot(second.academic_group.id)
    lk.save(proof, Credentials("test-only", "changed-only-for-local-tests"), consents, 1, uuid4())
    assert job()["account_revision"] == 2 and job()["status"] == "queued"
    assert public.snapshot(second.academic_group.id) == snapshot


async def test_login_only_queue_keeps_consent_bound_session_without_collection(app, monkeypatch, request):
    """Native YDB lease, credential envelope, restart, re-entry and invalidation."""
    from time import perf_counter
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from test_registration_api import TEST_LK_KEYRING

    from studgroup_api.adapters.admin_diagnostics import Code
    from studgroup_api.adapters.university_account_crypto import ClientKeyProvider, EnvelopeCipher
    from studgroup_api.application import lk_worker
    from studgroup_api.application.academic_group import AcademicGroupService
    from studgroup_api.application.university_account import (
        RegistrationAccountStore,
        UniversityAccountService,
    )
    from studgroup_api.domain.university_account import ConsentInput, Credentials, SessionProof
    from studgroup_api.manual.ranepa_manual_captcha import ManualBridge
    from studgroup_api.storage.bootstrap_ydb import PersonalQueue

    store = app.state.registration_store
    monkeypatch.setattr(store, "consent_version", None)
    monkeypatch.setattr(store, "lk_worker", True)
    tid = synthetic_id()
    allowed = frozenset({tid})
    service = RegistrationService(store, settings().registration_test_signing_key.get_secret_value(),
                                  consent_version=None, allowed_ids=allowed)

    def cipher():
        return EnvelopeCipher(ClientKeyProvider(TEST_LK_KEYRING.get_secret_value(), environment="staging"))

    groups = AcademicGroupService(service, AcademicGroupCatalog(app.state.database), cipher())
    account = UniversityAccountService(RegistrationAccountStore(service), cipher(), environment="staging", enabled=True)
    initial, token = service.authenticate(launch(tid), None, False, None, None)
    uid, sid = initial.user_id, initial.registration_session_id
    proof = SessionProof(token, sid)
    service.save_profile(token, str(sid), "Synthetic")
    selected_code = code()
    groups.save(token, str(sid), "ranepa", selected_code)
    consents = tuple(ConsentInput(d.purpose, d.version, d.digest, True) for d in account.documents(proof))

    def cleanup(repo):
        for table in ("personal_bootstrap_jobs", "lk_browser_sessions"):
            decl, params = repo.parameters(table, {"user_id": str(uid)})
            repo.rows(f"{decl} DELETE FROM {table} WHERE user_id=$user_id;", params)

    request.addfinalizer(lambda: store.run_native(cleanup))
    credentials = Credentials("test-only", "only-for-local-tests")
    account.save(proof, credentials, consents, 0, uuid4())

    def row(table):
        return store.run_native(lambda repo: repo.one(table, str(uid)))

    cookies = {"cookies": [{"domain": "my.ranepa.ru", "name": "example", "value": "cookie-sentinel"}], "origins": []}
    browser = SimpleNamespace(context=SimpleNamespace(storage_state=AsyncMock(return_value=cookies)))
    notices, observations = [], []

    def fixture_login(factory, creds, *, manual, verified, restored, leased):
        assert creds == credentials and leased and callable(manual)
        assert factory() == (cookies if restored else None)
        assert PersonalQueue(store).claim(login_ids=allowed) is None
        asyncio.run(verified(browser, restored))
        observations.append(restored)

    monkeypatch.setattr(lk_worker, "check_login", fixture_login)
    monkeypatch.setattr(lk_worker, "isolated_page", lambda storage: storage)
    monkeypatch.setattr(lk_worker, "publish", lambda event, **kw: notices.append(event))
    queue = PersonalQueue(store)
    assert queue.claim(login_ids=frozenset({synthetic_id()})) is None

    def run():
        return lk_worker.LoginWorker(queue, cipher(), allowed, ManualBridge()).run_once()

    assert await asyncio.to_thread(run)
    assert notices[-1] == Code.LK_AUTH_SUCCESS
    assert row("university_account_state")["verified_revision"] == 1
    assert b"cookie-sentinel" not in row("lk_browser_sessions")["ciphertext"]
    assert row("client_enrollment") is None
    job = row("personal_bootstrap_jobs")
    assert job["status"] == "queued" and job["stage"] == "waiting"
    assert job["verification_revision"] and not job["data_revision"] and not job["enrollment_revision"]
    assert not run()
    raw = launch(tid)
    new, cookie = service.authenticate(raw, None, False, None, None)
    assert row("university_account_state")["verified_revision"] is None
    assert await asyncio.to_thread(run)
    assert observations == [False, True] and notices[-2:] == [Code.LK_SESSION_RESTORED, Code.LK_AUTH_SUCCESS]
    service.authenticate(raw, None, False, cookie, str(new.registration_session_id))
    assert not run()

    from studgroup_api.application.academic_data import owner_snapshot, pack
    from studgroup_api.domain.bootstrap import Collection, PersonalResult, RealEnrollment
    from studgroup_api.domain.telegram_connection import Member, StartEvent
    from studgroup_api.onboarding_boundary import OnboardingBoundary
    from studgroup_api.storage.telegram_connection_pg import PostgresTelegramGroups

    # Real isolated stores, with only Telegram transport substituted. The
    # student's explicit chat selection must remain preliminary while the
    # authoritative collection is pending, then become one durable binding.
    shared_chats = PostgresTelegramGroups(app.state.database, lambda: datetime.now(UTC))
    bot = Mock()
    bot.config.namespace = "telegram:" + service.signing_key.partition(":")[0]
    bot.launch_url.side_effect = lambda value: value
    bot.bot.return_value = Member("administrator", can_manage_chat=True)
    bot.member.return_value = Member("creator")
    boundary = OnboardingBoundary(service, bot, shared_chats, promotion_allowed=allowed)
    # Exercise the actual private issuance path against isolated PG/YDB.
    # Only durations leave the test, never a link or an identity.
    commits = []
    checkouts = []
    original_commit = store.commit
    original_checkout = store.pool.checkout

    def timed_commit(tx, deadline):
        started = perf_counter()
        original_commit(tx, deadline)
        commits.append(round((perf_counter() - started) * 1000, 2))

    @contextmanager
    def timed_checkout(**kwargs):
        started = perf_counter()
        with original_checkout(**kwargs) as session:
            checkouts.append(round((perf_counter() - started) * 1000, 2))
            yield session

    with monkeypatch.context() as patch:
        patch.setattr(store, "commit", timed_commit)
        patch.setattr(store, "pool", SimpleNamespace(checkout=timed_checkout))
        started = perf_counter()
        chat, active_sid = boundary.for_request(token, str(sid))
        issued = chat.issue(active_sid)
        elapsed = round((perf_counter() - started) * 1000, 2)
    assert len(commits) == 2
    bot.bot.assert_not_called()
    bot.member.assert_not_called()
    print(f"SG issue ms total={elapsed} pool={checkouts} commits={commits}")
    chat_id = -synthetic_id()
    assert boundary.start(StartEvent(bot.config.namespace, 1, issued.launch_url, tid, chat_id, "group", "Synthetic chat"))
    assert chat.confirm(active_sid, chat.state(active_sid).candidate_id).status == "verified"
    assert not boundary.reconcile(token, str(sid))
    assert shared_chats.binding(store.run_native(lambda repo: repo.get_group_selection(uid)).group.id) is None

    collecting = PersonalQueue(store, collection_ids=allowed, cipher=cipher())
    claimed = collecting.claim()
    assert claimed and collecting.renew(claimed) and not collecting.claim()
    access = store.run_native(lambda repo: lk_worker.authorize(repo, claimed.task, allowed))
    enrollment = RealEnrollment(uid, 1, selected_code, claimed.task.selection_version,
                                UUID(access.storage_id), UUID(access.access_id), datetime.now(UTC))
    data = Collection(pack({"lessons": []}), pack({"cards": ["private-sentinel"]}),
                      pack({"current": [{"score": 0}]}))
    result = PersonalResult(data.revision(), uuid4().hex, uuid4().hex, claimed.task.group_id,
                            True, True, True, enrollment, data)
    assert collecting.persisting(claimed) and collecting.succeed(claimed, result)
    assert not collecting.succeed(claimed, result)
    assert row("client_enrollment") and b"private-sentinel" not in row("personal_collection")["ciphertext"]
    saved = owner_snapshot(service, store, app.state.database, cipher(), token, str(sid), allowed)
    assert saved and saved["attendance"]["cards"] == ["private-sentinel"] and not saved["personal_stale"]
    assert boundary.reconcile(token, str(sid))
    bound = shared_chats.binding(claimed.task.group_id)
    assert bound and bound.chat_id == chat_id and bound.installation.value == "active"
    assert boundary.reconcile(token, str(sid))
    assert shared_chats.binding(claimed.task.group_id) == bound

    account.save(proof, Credentials("test-only", "changed-only-for-local-tests"), consents, 1, uuid4())
    assert row("lk_browser_sessions") is None and row("personal_collection") is None
    lease = queue.claim(login_ids=allowed)
    assert lease and lease.task.account_revision == 2 and queue.renew(lease, True)
    assert row("personal_bootstrap_jobs")["stage"] == "waiting"
    assert not queue.claim(login_ids=allowed)
    groups.save(token, str(sid), "ranepa", code())
    assert not queue.renew(lease) and not queue.fail(lease, "source_rejected", False)
    next_lease = queue.claim(login_ids=allowed)
    assert next_lease and next_lease.task.selection_version == 2
    assert queue.fail(next_lease, "source_rejected", False)
    assert row("personal_bootstrap_jobs")["status"] == "failed"
    assert queue.claim(login_ids=allowed) is None
