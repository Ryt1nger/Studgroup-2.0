"""Real local PG/YDB route and transaction coverage; synthetic fixtures only."""

import asyncio
import logging
from io import StringIO
from uuid import UUID, uuid4

import pytest
import ydb
from test_academic_group_api import app as group_app
from test_academic_group_api import choose, code, named
from test_registration_api import check_error, client_for, context, launch, login, settings
from test_ydb_storage import synthetic_id

from studgroup_api.adapters.university_account_crypto import Envelope, WrappedKey
from studgroup_api.api.registration import COOKIE
from studgroup_api.application.registration import RegistrationService
from studgroup_api.application.university_account import RegistrationAccountTransaction
from studgroup_api.domain.university_account import (
    AccountError,
    AuthorizedContext,
    Credentials,
    SessionProof,
)
from studgroup_api.main import create_app
from studgroup_api.observability import LOGGER
from studgroup_api.storage.ydb_repository import YdbRepository

app = group_app
pytestmark = [pytest.mark.integration, pytest.mark.anyio]
PATH = "/registration/university-account"
LOGIN = "synthetic-credential-sentinel"
PASSWORD = "  synthetic-secret-sentinel-Ж🔑  "


async def enrolled(client, uid=None, key=None):
    state = await named(client, uid)
    response = await choose(client, state, key or code())
    assert response.status_code == 200
    return response.json()


async def body_for(client, state, revision=0, operation=None):
    response = await client.get(PATH + "/consent", headers=context(state))
    assert response.status_code == 200
    docs = response.json()["documents"]
    assert len(docs) == 2 and all(d["synthetic"] is True for d in docs)
    assert len({d["purpose"] for d in docs}) == 2
    return {
        "login": LOGIN, "password": PASSWORD,
        "expected_revision": revision, "operation_id": operation or str(uuid4()),
        "consents": [{k: d[k] for k in ("purpose", "version", "document_sha256")} |
                     {"accepted": True} for d in docs],
    }


def deletion(state, revision, operation=None):
    return {**context(state), "If-Match": f'"{revision}"',
            "X-Operation-ID": operation or str(uuid4())}


def rows(app, user):
    store = app.state.registration_store
    return store.run_native(lambda repo: (
        repo.one("university_account_state", user),
        repo.one("university_account_secrets", user),
        repo.select("consent_records", {"user_id": user}),
        repo.select("university_account_operations", {"user_id": user}),
    ))


async def test_real_envelope_consent_update_delete_and_resume(app, caplog, monkeypatch):
    stream = StringIO()
    monkeypatch.setattr(LOGGER, "handlers", [logging.StreamHandler(stream)])
    async with client_for(app) as client:
        s = await enrolled(client)
        h = context(s)
        body = await body_for(client, s)
        initial = await client.get(PATH, headers=h)
        assert initial.status_code == 200 and initial.json()["revision"] == 0
        response = await client.put(PATH, json=body, headers=h)
        assert response.status_code == 200, response.text
        assert response.headers["Cache-Control"] == "no-store"
        assert "set-cookie" not in response.headers
        saved = response.json()
        receipt = {**h, "X-Operation-ID": body["operation_id"]}
        assert (await client.get(PATH, headers=receipt)).json() == saved
        unknown = await client.get(PATH, headers={**h, "X-Operation-ID": str(uuid4())})
        assert unknown.status_code == 409 and unknown.json()["error"]["code"] == "operation_id_conflict"
        assert saved == {
            "credentials_status": "saved", "verification_status": "not_verified",
            "revision": 1, "storage_consent_status": "accepted",
            "access_consent_status": "accepted",
        }
        progress = (await client.get("/registration/state", headers=h)).json()
        assert progress["next_step"] == "bot_connection"
        assert progress["registration_complete"] is False
        assert progress["access_scope"] == "registration"
        r, secret, events, ops = rows(app, s["user_id"])
        assert r["revision"] == secret["revision"] == 1
        assert len(events) == 2 and len(ops) == 1
        assert {e["purpose"] for e in events} == {
            "university_account_storage", "university_account_access",
        }
        assert all(e["event_type"] == "accepted" and e["synthetic"] == 1 for e in events)
        for value in (LOGIN, PASSWORD):
            assert value not in repr((r, secret, events, ops))
            assert value not in response.text
            assert value.encode() not in secret["ciphertext"]
        envelope = Envelope(secret["nonce"], secret["ciphertext"], WrappedKey(
            secret["kek_id"], secret["kek_version"], secret["wrapped_nonce"], secret["wrapped_dek"],
        ))
        binding = AuthorizedContext(
            UUID(s["user_id"]), "ranepa", UUID(s["registration_session_id"]),
            UUID(s["academic_group"]["id"]), 1,
        )
        assert app.state.university_account_cipher.open(envelope, binding, 1) == Credentials(LOGIN, PASSWORD)
        assert (await client.put(PATH, json=body, headers=h)).json() == saved
        assert len(rows(app, s["user_id"])[2]) == 2
        update = await body_for(client, s, 1)
        update["password"] += "updated"
        updated = await client.put(PATH, json=update, headers=h)
        assert updated.status_code == 200 and updated.json()["revision"] == 2
        assert (await client.get(PATH, headers=receipt)).status_code == 409
        assert updated.json()["verification_status"] == "not_verified"
        edited = await client.put("/registration/profile", json={"display_name": "Synthetic edited"}, headers=h)
        assert edited.json()["next_step"] == "bot_connection"
        assert (await choose(client, s, s["academic_group"]["group_code"])).json()["next_step"] == "bot_connection"
        delete_headers = deletion(s, 2)
        deleted = await client.delete(PATH, headers=delete_headers)
        assert deleted.status_code == 200 and deleted.json()["revision"] == 3
        assert deleted.json()["storage_consent_status"] == deleted.json()["access_consent_status"] == "withdrawn"
        assert (await client.delete(PATH, headers=delete_headers)).json() == deleted.json()
        assert (await client.put(PATH, json=body, headers=h)).json() == deleted.json()
        r, secret, events, ops = rows(app, s["user_id"])
        assert r["revision"] == 3 and secret is None and len(ops) == 3
        accepted = {e["event_id"] for e in events if e["event_type"] == "accepted"}
        withdrawals = [e for e in events if e["event_type"] == "withdrawn"]
        assert len(accepted) == 4 and len(withdrawals) == 2
        assert all(e["related_acceptance_id"] in accepted for e in withdrawals)
        assert (await client.get("/registration/state", headers=h)).json()["next_step"] == "university_account"
        assert LOGIN not in stream.getvalue() + caplog.text
        assert PASSWORD not in stream.getvalue() + caplog.text


async def test_real_route_guards_and_duplicate_keys(app):
    async with client_for(app) as a, client_for(app) as b:
        check_error(await a.get(PATH), 401, "session_invalid")
        before_group = await named(a)
        check_error(await a.get(PATH, headers=context(before_group)), 409, "registration_step_conflict")
        s = await enrolled(a)
        other = await enrolled(b)
        body = await body_for(a, s)
        check_error(await a.put(PATH, json=body, headers=context(other)), 409, "session_context_mismatch")
        check_error(await a.put(PATH, json=body, headers={**context(s), "Origin": "https://evil.test"}), 403, "origin_not_allowed")
        bad = {**body, "consents": [body["consents"][0], body["consents"][0]]}
        check_error(await a.put(PATH, json=bad, headers=context(s)), 403, "university_consent_required")
        check_error(await a.put(PATH, json={**body, "user_id": other["user_id"]}, headers=context(s)), 422, "validation_error")
        duplicate = '{"login":"a","login":"b","password":"synthetic"}'
        check_error(await a.put(PATH, content=duplicate, headers={
            **context(s), "Content-Type": "application/json",
        }), 422, "validation_error")
        check_error(await a.get(PATH + "/", headers=context(s)), 404, "not_found")
        assert rows(app, s["user_id"]) == (None, None, [], [])
        assert rows(app, other["user_id"]) == (None, None, [], [])


@pytest.mark.parametrize("committed", [False, True])
async def test_real_unknown_commit_save_recovery(app, monkeypatch, committed):
    store = app.state.registration_store
    async with client_for(app) as client:
        s = await enrolled(client)
        body = await body_for(client, s)
        original = store.commit
        calls = 0

        def uncertain(tx, deadline):
            nonlocal calls
            calls += 1
            if calls == 1:
                return original(tx, deadline)
            if committed:
                original(tx, deadline)
            raise ydb.Undetermined("synthetic acknowledgement lost")

        with monkeypatch.context() as patch:
            patch.setattr(store, "commit", uncertain)
            check_error(await client.put(PATH, json=body, headers=context(s)), 503, "dependency_unavailable")
        assert calls == 2
        assert (rows(app, s["user_id"])[1] is not None) == committed
        recovered = await client.put(PATH, json=body, headers=context(s))
        assert recovered.status_code == 200 and recovered.json()["revision"] == 1
        assert len(rows(app, s["user_id"])[2]) == 2


async def test_real_atomic_failure_and_key_outage(app, monkeypatch):
    async with client_for(app) as client:
        s = await enrolled(client)
        body = await body_for(client, s)
        h = context(s)
        original = YdbRepository.apply_university_account

        def fail(repo, *args):
            original(repo, *args)
            raise RuntimeError("synthetic rollback")

        with monkeypatch.context() as patch:
            patch.setattr(YdbRepository, "apply_university_account", fail)
            check_error(await client.put(PATH, json=body, headers=h), 500, "internal_error")
        assert rows(app, s["user_id"]) == (None, None, [], [])
        assert (await client.get("/registration/state", headers=h)).json()["next_step"] == "university_account"

        def fail_wrap(*args):
            raise RuntimeError("synthetic key unavailable")

        provider = app.state.university_account_cipher._provider
        with monkeypatch.context() as patch:
            patch.setattr(provider, "wrap", fail_wrap)
            check_error(await client.put(PATH, json=body, headers=h), 503, "credential_encryption_unavailable")
        assert rows(app, s["user_id"]) == (None, None, [], [])
        assert (await client.put(PATH, json=body, headers=h)).status_code == 200
        with monkeypatch.context() as patch:
            patch.setattr(provider, "wrap", fail_wrap)
            assert (await client.delete(PATH, headers=deletion(s, 1))).status_code == 200
        assert rows(app, s["user_id"])[1] is None


async def test_real_concurrent_revision_cas(app):
    uid, key = synthetic_id(), code()
    async with client_for(app) as a, client_for(app) as b:
        sa, sb = await enrolled(a, uid, key), await enrolled(b, uid, key)
        first, second = await body_for(a, sa), await body_for(b, sb)
        replies = await asyncio.gather(
            a.put(PATH, json=first, headers=context(sa)),
            b.put(PATH, json=second, headers=context(sb)),
        )
        assert sorted(r.status_code for r in replies) == [200, 409]
        assert len(rows(app, sa["user_id"])[2]) == 2
        check_error(next(r for r in replies if r.status_code == 409), 409, "university_account_revision_conflict")
        update = await body_for(a, sa, 1)
        replies = await asyncio.gather(
            a.put(PATH, json=update, headers=context(sa)),
            b.delete(PATH, headers=deletion(sb, 1)),
        )
        assert sorted(r.status_code for r in replies) == [200, 409]
        status = (await a.get(PATH, headers=context(sa))).json()
        assert status["revision"] == 2
        assert (rows(app, sa["user_id"])[1] is not None) == (status["credentials_status"] == "saved")


@pytest.mark.parametrize("committed", [False, True])
async def test_real_unknown_commit_delete_recovery(app, monkeypatch, committed):
    store = app.state.registration_store
    async with client_for(app) as client:
        state = await enrolled(client)
        body = await body_for(client, state)
        assert (await client.put(PATH, json=body, headers=context(state))).status_code == 200
        headers = deletion(state, 1)
        original = store.commit
        calls = 0

        def uncertain(tx, deadline):
            nonlocal calls
            calls += 1
            if committed:
                original(tx, deadline)
            raise ydb.Undetermined("synthetic acknowledgement lost")

        with monkeypatch.context() as patch:
            patch.setattr(store, "commit", uncertain)
            check_error(await client.delete(PATH, headers=headers), 503, "dependency_unavailable")
        assert calls == 1
        assert (rows(app, state["user_id"])[1] is None) == committed
        recovered = await client.delete(PATH, headers=headers)
        assert recovered.status_code == 200 and recovered.json()["revision"] == 2
        assert recovered.json()["storage_consent_status"] == "withdrawn"
        assert recovered.json()["access_consent_status"] == "withdrawn"
        assert len(rows(app, state["user_id"])[2]) == 4
        assert len(rows(app, state["user_id"])[3]) == 2


def recover_ciphertext(app, client, state, revision):
    """Use the same session/group guard and transaction as registration writes."""
    store = app.state.registration_store
    registration = RegistrationService(
        store, app.state.settings.registration_test_signing_key.get_secret_value(),
    )
    proof = SessionProof(client.cookies[COOKIE], state["registration_session_id"])

    def read(repo):
        authorized = RegistrationAccountTransaction(registration, repo).authorize(proof)
        return authorized, repo.university_account_envelope(authorized, revision)

    return store.run_transaction(read)


async def test_real_ydb_recovery_after_app_restart(app):
    # Existing app fixture owns only an independent idle pool. The writer
    # app/driver/key provider actually shut down before the reader is created.
    configured = settings()
    uid = synthetic_id()
    writer = create_app(configured)
    async with writer.router.lifespan_context(writer), client_for(writer) as client:
        state = await enrolled(client, uid)
        body = await body_for(client, state)
        response = await client.put(PATH, json=body, headers=context(state))
        assert response.status_code == 200 and response.json()["revision"] == 1
        before = rows(writer, state["user_id"])
        old_context, old_envelope = recover_ciphertext(writer, client, state, 1)
        assert writer.state.university_account_cipher.open(old_envelope, old_context, 1) == Credentials(LOGIN, PASSWORD)

    reader = create_app(configured)
    async with reader.router.lifespan_context(reader), client_for(reader) as client:
        resumed = await login(client, launch(uid))
        assert resumed["user_id"] == state["user_id"]
        assert resumed["registration_session_id"] != state["registration_session_id"]
        assert resumed["next_step"] == "bot_connection"
        status = (await client.get(PATH, headers=context(resumed))).json()
        assert status["revision"] == 1 and status["verification_status"] == "not_verified"
        restored_context, restored_envelope = recover_ciphertext(reader, client, resumed, 1)
        assert restored_envelope == old_envelope
        assert reader.state.university_account_cipher.open(restored_envelope, restored_context, 1) == Credentials(LOGIN, PASSWORD)
        assert rows(reader, state["user_id"]) == before
        with pytest.raises(AccountError, match="university_account_revision_conflict"):
            recover_ciphertext(reader, client, resumed, 0)
        updated = await client.put(PATH, json=await body_for(client, resumed, 1), headers=context(resumed))
        assert updated.status_code == 200 and updated.json()["revision"] == 2
        with pytest.raises(AccountError, match="university_account_revision_conflict"):
            recover_ciphertext(reader, client, resumed, 1)
        assert (await client.delete(PATH, headers=deletion(resumed, 2))).status_code == 200
        with pytest.raises(AccountError, match="university_consent_required"):
            recover_ciphertext(reader, client, resumed, 3)


async def test_real_ydb_missing_key_does_not_overwrite_or_prevent_delete(app):
    uid = synthetic_id()
    async with client_for(app) as client:
        state = await enrolled(client, uid)
        response = await client.put(PATH, json=await body_for(client, state), headers=context(state))
        assert response.status_code == 200
        before = rows(app, state["user_id"])

    # No hidden random fallback when a process starts without the test keyring.
    absent = create_app(settings().model_copy(update={"registration_test_lk_keyring": None}))
    async with absent.router.lifespan_context(absent), client_for(absent) as client:
        resumed = await login(client, launch(uid))
        assert resumed["next_step"] == "bot_connection"
        status = await client.get(PATH, headers=context(resumed))
        assert status.status_code == 200 and status.json()["revision"] == 1
        authorized, envelope = recover_ciphertext(absent, client, resumed, 1)
        with pytest.raises(AccountError, match="credential_integrity_error"):
            absent.state.university_account_cipher.open(envelope, authorized, 1)
        replacement = await body_for(client, resumed, 1)
        check_error(await client.put(PATH, json=replacement, headers=context(resumed)), 503,
                    "credential_encryption_unavailable")
        assert rows(absent, state["user_id"]) == before
        response = await client.delete(PATH, headers=deletion(resumed, 1))
        assert response.status_code == 200 and response.json()["revision"] == 2
        assert response.json()["storage_consent_status"] == "withdrawn"
        assert response.json()["access_consent_status"] == "withdrawn"
        assert rows(absent, state["user_id"])[1] is None
