"""Native local PostgreSQL/YDB + mounted feature routes; synthetic Telegram only."""
import asyncio
from datetime import UTC, datetime, timedelta
from time import monotonic
from uuid import UUID, uuid4

import pytest
import ydb
from test_academic_group_api import app as group_app
from test_academic_group_api import code
from test_registration_api import check_error, client_for, context, settings
from test_university_account_api import PATH as LK_PATH
from test_university_account_api import body_for, deletion, enrolled
from test_ydb_storage import synthetic_id

from studgroup_api.domain.telegram_connection import (
    ChangeEvent,
    ConnectionCode,
    ConnectionError,
    Member,
    StartEvent,
)
from studgroup_api.main import create_app
from studgroup_api.storage.telegram_connection_pg import PostgresTelegramGroups

app = group_app
pytestmark = [pytest.mark.integration, pytest.mark.anyio]
PATH = "/registration/telegram-connection"


def assert_internal_proof(app, state, *, installer=True, enrollment=True):
    """Test fixture only: never reachable from a public route."""
    def seed(repo):
        repo.insert("telegram_synthetic_prerequisites", {
            "user_id": state["user_id"], "group_id": state["academic_group"]["id"],
            "account_revision": 1, "selection_revision": 1,
            "verification_revision": str(uuid4()),
            "enrollment_revision": str(uuid4()) if enrollment else "",
            "installer_entitled": installer,
        })
    app.state.registration_store.run_native(seed)


async def student(app, client, uid, key, *, installer=True):
    state = await enrolled(client, uid, key)
    body = await body_for(client, state)
    response = await client.put(LK_PATH, json=body, headers=context(state))
    assert response.status_code == 200
    assert_internal_proof(app, state, installer=installer)
    return state


async def candidate(app, client, state, uid, chat, monkeypatch):
    boundary = app.state.telegram_connection_boundary
    token = uuid4().hex + "x" * 11
    monkeypatch.setattr(boundary, "token_factory", lambda: token)
    response = await client.post(PATH + "/attempt", json={}, headers=context(state))
    assert response.status_code == 200, response.text
    assert response.json()["launch_url"] is None
    assert token not in response.text
    event = StartEvent("synthetic", uuid4().int % (1 << 64), token, uid, chat, "supergroup", "Fixture chat")
    assert boundary.for_synthetic_events().start(event)
    response = await client.get(PATH, headers=context(state))
    assert response.status_code == 200, response.text
    assert response.json()["action"] == "confirm"
    return response.json()["candidate"]["candidate_id"]


async def test_real_connection_targeted_revocation_and_same_chat_restore(app, monkeypatch):
    uid, other = synthetic_id(), synthetic_id()
    chat = -synthetic_id()
    key = code()
    async with client_for(app) as a, client_for(app) as b:
        first = await student(app, a, uid, key)
        later = await student(app, b, other, key, installer=False)
        assert (await b.get(PATH, headers=context(later))).json()["action"] == "wait_for_installer"
        telegram = app.state.synthetic_telegram
        telegram.set_bot(chat, Member("administrator", can_manage_chat=True))
        telegram.set_member(chat, uid, Member("creator"))
        telegram.set_member(chat, other, Member("member"))
        cid = await candidate(app, a, first, uid, chat, monkeypatch)
        assert (await b.get(PATH, headers=context(later))).json()["candidate"] is None
        started = monotonic()
        result = await a.post(PATH + "/confirm", json={"candidate_id": cid}, headers=context(first))
        elapsed = monotonic() - started
        print(f"synthetic local confirm elapsed {elapsed:.3f}s")
        assert result.status_code == 200, result.text
        assert result.json()["status"] == "verified"
        assert result.json()["registration_complete"] is False
        assert result.json()["access_scope"] == "registration"
        assert result.headers["Cache-Control"] == "no-store"
        progress = (await a.get("/registration/state", headers=context(first))).json()
        assert progress["next_step"] == "bot_connection"
        assert progress["registration_complete"] is False and progress["access_scope"] == "registration"
        assert (await b.post(PATH + "/verify", json={}, headers=context(later))).json()["status"] == "verified"
        check_error(await b.post(PATH + "/attempt", json={}, headers=context(later)), 409, "telegram_connection_already_linked")
        boundary = app.state.telegram_connection_boundary
        event = ChangeEvent("synthetic", uuid4().int % (1 << 64), chat, False, other)
        telegram.set_member(chat, other, Member("left"))
        boundary.for_synthetic_events().changed(event)
        boundary.for_synthetic_events().changed(event)
        assert (await a.get(PATH, headers=context(first))).json()["status"] == "verified"
        assert (await b.get(PATH, headers=context(later))).json()["status"] != "verified"
        telegram.set_bot(chat, Member("left"))
        boundary.for_synthetic_events().changed(ChangeEvent("synthetic", uuid4().int % (1 << 64), chat, True))
        assert (await a.get(PATH, headers=context(first))).json()["status"] == "connection_lost"
        check_error(await a.post(PATH + "/verify", json={}, headers=context(first)), 409, "telegram_bot_missing")
        telegram.set_bot(chat, Member("administrator", can_manage_chat=True))
        assert (await a.post(PATH + "/verify", json={}, headers=context(first))).json()["status"] == "verified"
        binding = boundary.groups.binding(UUID(first["academic_group"]["id"]))
        assert binding.chat_id == chat
        assert (await a.delete(LK_PATH, headers=deletion(first, 1))).status_code == 200
        check_error(await a.get(PATH, headers=context(first)), 403, "telegram_consents_required")
        assert (await a.get("/registration/state", headers=context(first))).json()["next_step"] == "university_account"


async def test_distinct_missing_prerequisites_and_http_guards(app):
    async with client_for(app) as client:
        state = await enrolled(client)
        h = context(state)
        check_error(await client.get(PATH, headers=h), 403, "telegram_consents_required")
        assert (await client.put(LK_PATH, json=await body_for(client, state), headers=h)).status_code == 200
        check_error(await client.get(PATH, headers=h), 409, "telegram_lk_verification_required")
        assert_internal_proof(app, state, enrollment=False)
        check_error(await client.get(PATH, headers=h), 409, "telegram_enrollment_required")
        check_error(await client.post(PATH + "/attempt", json={"verified": True}, headers=h), 422, "validation_error")
        check_error(await client.post(PATH + "/confirm", content='{"candidate_id":"a","candidate_id":"b"}',
                                     headers={**h, "Content-Type": "application/json"}), 422, "validation_error")
        check_error(await client.get(PATH + "/", headers=h), 404, "not_found")
        check_error(await client.get(PATH + "?user_id=anything", headers=h), 422, "validation_error")


@pytest.mark.parametrize("committed", [False, True])
async def test_real_pg_uncertain_binding_restart(app, monkeypatch, committed):
    uid = synthetic_id()
    chat = -synthetic_id()
    async with client_for(app) as client:
        state = await student(app, client, uid, code())
        telegram = app.state.synthetic_telegram
        telegram.set_bot(chat, Member("administrator", can_manage_chat=True))
        telegram.set_member(chat, uid, Member("creator"))
        cid = await candidate(app, client, state, uid, chat, monkeypatch)
        groups = app.state.telegram_connection_boundary.groups
        original = groups.bind
        def uncertain(*args, **kwargs):
            if committed:
                original(*args, **kwargs)
            raise ConnectionError(ConnectionCode.DEPENDENCY)
        with monkeypatch.context() as patch:
            patch.setattr(groups, "bind", uncertain)
            check_error(await client.post(PATH + "/confirm", json={"candidate_id": cid}, headers=context(state)),
                        503, "dependency_unavailable")
        assert (await client.get(PATH, headers=context(state))).json()["action"] == "recover"
        # New app/driver/pool; only the synthetic external fixture is reconstructed.
        restarted = create_app(settings())
        async with restarted.router.lifespan_context(restarted), client_for(restarted) as new:
            new.cookies.update(client.cookies)
            restarted.state.synthetic_telegram.set_bot(chat, Member("administrator", can_manage_chat=True))
            restarted.state.synthetic_telegram.set_member(chat, uid, Member("creator"))
            recovered = await new.post(PATH + "/verify", json={}, headers=context(state))
            assert recovered.status_code == 200, recovered.text
            assert recovered.json()["status"] == "verified"


async def test_real_competing_chats_unique_group(app):
    uid = synthetic_id()
    async with client_for(app) as client:
        state = await student(app, client, uid, code())
        group = UUID(state["academic_group"]["id"])
        groups = PostgresTelegramGroups(app.state.database, lambda: datetime.now(UTC))
        chat_a, chat_b = -synthetic_id(), -synthetic_id()
        async def run(chat):
            try:
                return await asyncio.to_thread(groups.bind, group, chat, uuid4(), 0,
                                               datetime.now(UTC) + timedelta(seconds=30))
            except ConnectionError as exc:
                assert exc.code == ConnectionCode.CHAT_CONFLICT
                return None
        results = await asyncio.gather(run(chat_a), run(chat_b))
        assert sum(value is not None for value in results) == 1
        assert groups.binding(group).chat_id in {chat_a, chat_b}


async def test_native_unknown_token_commit(app, monkeypatch):
    async with client_for(app) as client:
        state = await student(app, client, synthetic_id(), code())
        store = app.state.registration_store
        original = store.commit
        # The issue route performs several read phases. Detect the token write
        # via the callback boundary rather than counting a fixed sequence.
        groups = app.state.telegram_connection_boundary.groups
        original_binding = groups.binding
        def binding(group):
            result = original_binding(group)
            def uncertain(tx, deadline):
                original(tx, deadline)
                raise ydb.Undetermined("synthetic lost token commit response")
            patch.setattr(store, "commit", uncertain)
            return result
        with monkeypatch.context() as patch:
            patch.setattr(groups, "binding", binding)
            check_error(await client.post(PATH + "/attempt", json={}, headers=context(state)), 503, "dependency_unavailable")
        # No raw token delivered; explicit new request safely rotates the digest.
        result = await client.post(PATH + "/attempt", json={}, headers=context(state))
        assert result.status_code == 200, result.text



@pytest.mark.parametrize("committed", [False, True])
async def test_real_revocation_before_pending_recovery(app, monkeypatch, committed):
    uid, other = synthetic_id(), synthetic_id()
    chat = -synthetic_id()
    key = code()
    async with client_for(app) as a, client_for(app) as b:
        first = await student(app, a, uid, key)
        later = await student(app, b, other, key, installer=False)
        telegram = app.state.synthetic_telegram
        telegram.set_bot(chat, Member("administrator", can_manage_chat=True))
        telegram.set_member(chat, uid, Member("creator"))
        telegram.set_member(chat, other, Member("member"))
        cid = await candidate(app, a, first, uid, chat, monkeypatch)
        groups = app.state.telegram_connection_boundary.groups
        original = groups.bind
        def uncertain(*args, **kwargs):
            if committed:
                original(*args, **kwargs)
            raise ConnectionError(ConnectionCode.DEPENDENCY)
        with monkeypatch.context() as patch:
            patch.setattr(groups, "bind", uncertain)
            check_error(await a.post(PATH + "/confirm", json={"candidate_id": cid}, headers=context(first)),
                        503, "dependency_unavailable")
        assert (await a.delete(LK_PATH, headers=deletion(first, 1))).status_code == 200
        recovered = await b.post(PATH + "/verify", json={}, headers=context(later))
        if committed:
            assert recovered.status_code == 200, recovered.text
            assert recovered.json()["status"] == "verified"
        else:
            check_error(recovered, 409, "telegram_connection_expired")
        assert (groups.binding(UUID(first["academic_group"]["id"])) is not None) == committed
        check_error(await a.get(PATH, headers=context(first)), 403, "telegram_consents_required")


async def test_real_revocation_in_cross_store_window(app, monkeypatch):
    uid = synthetic_id()
    chat = -synthetic_id()
    async with client_for(app) as client:
        state = await student(app, client, uid, code())
        telegram = app.state.synthetic_telegram
        telegram.set_bot(chat, Member("administrator", can_manage_chat=True))
        telegram.set_member(chat, uid, Member("creator"))
        cid = await candidate(app, client, state, uid, chat, monkeypatch)
        groups = app.state.telegram_connection_boundary.groups
        original = groups.bind
        store = app.state.registration_store
        def raced(*args, **kwargs):
            # Real YDB commit between last original-auth read and PG binding.
            store.run_transaction(lambda repo: repo.revoke_session(
                UUID(state["registration_session_id"]), datetime.now(UTC),
            ))
            return original(*args, **kwargs)
        with monkeypatch.context() as patch:
            patch.setattr(groups, "bind", raced)
            check_error(await client.post(PATH + "/confirm", json={"candidate_id": cid}, headers=context(state)),
                        401, "session_invalid")
        assert groups.binding(UUID(state["academic_group"]["id"])) is not None
        rows = store.run_native(lambda repo: repo.select("telegram_group_memberships", {
            "user_id": state["user_id"], "group_id": state["academic_group"]["id"],
        }))
        assert rows == []
