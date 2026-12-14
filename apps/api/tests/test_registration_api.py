import asyncio
import base64
import hashlib
import json
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr, ValidationError
from test_registration_domain import TEST_KEY, proof_fields, signed

from studgroup_api.api.registration import CONTEXT_HEADER, COOKIE
from studgroup_api.config import Settings
from studgroup_api.main import create_app
from studgroup_api.observability import LOGGER
from studgroup_api.storage.ydb import YdbStore
from studgroup_api.storage.ydb_repository import YdbRepository, timestamp

ORIGIN = "https://testserver"
# Random per suite, retained by fixtures across independent app lifespans.
TEST_LK_KEYRING = SecretStr(json.dumps({
    "active_version": "test-v1",
    "keys": {"test-v1": base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")},
}))
CONSENT = {"version": "identity-profile-test-v1", "accepted": True}


def launch(user_id: int, *, age: int = 0) -> str:
    return signed(proof_fields(
        user_id, datetime.now(UTC) - timedelta(seconds=age), uuid4().hex,
    ))


def payload(raw: str) -> dict:
    return {"init_data": raw, "test_consent": CONSENT}


def context(state: dict) -> dict:
    return {CONTEXT_HEADER: state["registration_session_id"], "Origin": ORIGIN}


def settings(*, enabled: bool = True, live: bool = True) -> Settings:
    dsn = (
        os.getenv("SG_DATABASE_URL") if live else None
    ) or "postgresql+psycopg://studgroup@127.0.0.1:1/studgroup_test"
    return Settings(
        environment="test", database_url=SecretStr(dsn),
        ydb_endpoint=os.getenv("SG_YDB_ENDPOINT") if live else None,
        ydb_database=os.getenv("SG_YDB_DATABASE") if live else None,
        registration_test_enabled=enabled,
        registration_test_signing_key=SecretStr(TEST_KEY),
        registration_test_lk_keyring=TEST_LK_KEYRING if enabled else None,
    )


@asynccontextmanager
async def client_for(app) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=ORIGIN, headers={"Origin": ORIGIN},
    ) as client:
        yield client


@pytest.fixture
async def live_app():
    if not os.getenv("SG_YDB_ENDPOINT"):
        pytest.skip("Set isolated YDB endpoint")
    app = create_app(settings())
    # Only synthetic identities in the explicitly validated local test DB.
    async with app.router.lifespan_context(app):
        yield app


def check_error(response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code
    assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]
    assert response.headers["Cache-Control"] == "no-store"
    assert "set-cookie" not in response.headers


async def login(client, raw, headers=None) -> dict:
    response = await client.post("/auth/telegram", json=payload(raw), headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()


@pytest.mark.anyio
async def test_gate_and_preflight_without_database() -> None:
    app = create_app(settings(enabled=False, live=False))
    async with app.router.lifespan_context(app), client_for(app) as c:
        check_error(await c.post("/auth/telegram", content=b"malformed"), 503, "registration_disabled")
        check_error(await c.get("/registration/state"), 503, "registration_disabled")
        assert (await c.get("/healthz")).json() == {"status": "ok"}
    app = create_app(settings(live=False))
    async with app.router.lifespan_context(app), client_for(app) as c:
        check_error(await c.post("/auth/telegram", json=payload("bad"), headers={"Origin": "https://evil.test"}), 403, "origin_not_allowed")
        check_error(await c.post("/auth/telegram", content=b"bad"), 415, "unsupported_media_type")
        check_error(await c.post("/auth/telegram", content=b"x"*32769, headers={"Content-Type": "application/json"}), 413, "request_too_large")

        async def oversized():
            yield b"x" * 20000
            yield b"x" * 20000

        check_error(await c.post("/auth/telegram", content=oversized(), headers={"Content-Type": "application/json"}), 413, "request_too_large")
        check_error(await c.post("/auth/telegram", json={"init_data": "bad"}), 422, "validation_error")
        check_error(await c.post("/auth/telegram", json={**payload("bad"), "test_consent": {**CONSENT, "accepted": False}}), 403, "test_consent_required")
        check_error(await c.post("/auth/telegram", json={**payload("bad"), "test_consent": {**CONSENT, "version": "wrong"}}), 403, "test_consent_required")
        check_error(await c.post("/auth/telegram", json={**payload("bad"), "user_id": "forged"}), 422, "validation_error")
        check_error(await c.post("/auth/telegram", json=payload("bad")), 401, "telegram_init_data_invalid")
        check_error(await c.post("/auth/telegram", json=payload(launch(123456, age=301))), 401, "telegram_init_data_expired")
        check_error(await c.post("/auth/telegram", json=payload(launch(123456))), 503, "dependency_unavailable")


@pytest.mark.parametrize("environment,key,origin", [
    ("local", TEST_KEY, ORIGIN),
    ("test", "123456:real-token-format", ORIGIN),
    ("test", TEST_KEY, "https://real.example.com"),
    ("test", TEST_KEY, "http://testserver"),
])
def test_fail_closed_configuration(environment, key, origin) -> None:
    with pytest.raises(ValidationError):
        Settings(
            environment=environment,
            database_url=SecretStr("postgresql+psycopg://studgroup@localhost/studgroup_test"),
            registration_test_enabled=True,
            registration_test_signing_key=SecretStr(key),
            registration_test_origin=origin,
        )


@pytest.mark.integration
@pytest.mark.anyio
async def test_identity_restore_context_switch_and_replay(live_app) -> None:
    a_id = (1 << 51) + int(uuid4().hex[:10], 16)
    b_id = a_id + 1
    raw_a = launch(a_id)
    async with client_for(live_app) as browser, client_for(live_app) as stranger:
        response = await browser.post("/auth/telegram", json=payload(raw_a))
        assert response.status_code == 200, response.text
        a = response.json()
        assert a["display_name"] is None and a["next_step"] == "display_name"
        assert a["registration_complete"] is False and a["access_scope"] == "registration"
        flags = response.headers["Set-Cookie"].lower()
        assert all(flag in flags for flag in ("httponly", "secure", "samesite=lax", "path=/", "max-age=86400"))
        assert "domain=" not in flags
        token_a = browser.cookies.get(COOKIE)
        assert token_a and token_a not in response.text

        check_error(await stranger.get("/registration/state", headers=context(a)), 401, "session_invalid")
        check_error(await browser.get("/registration/state"), 409, "session_context_mismatch")
        check_error(await stranger.post("/auth/telegram", json=payload(raw_a)), 409, "telegram_init_data_replayed")
        retry = await browser.post("/auth/telegram", json=payload(raw_a), headers=context(a))
        assert retry.json() == a and "set-cookie" not in retry.headers
        check_error(await browser.put("/registration/profile", json={"display_name": "A"*81}, headers=context(a)), 422, "validation_error")
        updated = await browser.put("/registration/profile", json={"display_name": "  Саша\u00a0 Иванов  "}, headers=context(a))
        assert updated.status_code == 200, updated.text
        assert updated.json()["display_name"] == "Саша Иванов"
        assert updated.json()["next_step"] == "academic_group"
        assert updated.json()["registration_complete"] is False
        assert (await browser.put("/registration/profile", json={"display_name": "Саша Иванов"}, headers=context(a))).json() == updated.json()
        assert (await browser.get("/registration/state", headers=context(a))).json() == updated.json()

        # New tab/instance with a different verified identity and shared cookie.
        b = await login(browser, launch(b_id))
        assert b["user_id"] != a["user_id"] and b["display_name"] is None
        token_b = browser.cookies.get(COOKIE)
        assert token_b != token_a
        stale_read, stale_write, stale_logout, current_read = await asyncio.gather(
            browser.get("/registration/state", headers=context(a)),
            browser.put("/registration/profile", json={"display_name": "Wrong tab"}, headers=context(a)),
            browser.delete("/auth/session", headers=context(a)),
            browser.get("/registration/state", headers=context(b)),
        )
        for stale in (stale_read, stale_write, stale_logout):
            check_error(stale, 409, "session_context_mismatch")
        assert current_read.json() == b
        check_error(await browser.post("/auth/telegram", json=payload(launch(a_id)), headers=context(a)), 409, "session_context_mismatch")
        assert browser.cookies.get(COOKIE) == token_b
        assert (await browser.get("/registration/state", headers=context(b))).json() == b
        check_error(await browser.post("/auth/telegram", json=payload(raw_a)), 409, "telegram_init_data_replayed")
        # A fresh proof with explicit current context switches accounts and revokes B.
        restored = await login(browser, launch(a_id), context(b))
        assert restored["user_id"] == a["user_id"]
        assert restored["display_name"] == "Саша Иванов"
        assert restored["next_step"] == "academic_group"
        assert restored["registration_session_id"] != a["registration_session_id"]
        assert token_b
        stranger.cookies.set(COOKIE, token_b)
        check_error(await stranger.get("/registration/state", headers=context(b)), 401, "session_invalid")

        logout = await browser.delete("/auth/session", headers=context(restored))
        assert logout.status_code == 200 and logout.json() == {"status": "ok"}
        assert "Max-Age=0" in logout.headers["Set-Cookie"]
        assert COOKIE not in browser.cookies
        again = await browser.delete("/auth/session", headers=context(restored))
        assert again.status_code == 200 and "set-cookie" not in again.headers
        check_error(await browser.post("/auth/telegram", json=payload(raw_a)), 409, "telegram_init_data_replayed")

    db: YdbStore = live_app.state.registration_store

    def inspect(repo: YdbRepository):
        account = repo.one("telegram_accounts", a_id)
        assert account is not None
        user_id = account["user_id"]
        assert len(repo.select("telegram_accounts", {"telegram_user_id": a_id})) == 1
        assert len(repo.select("registration_sessions", {"user_id": user_id})) == 1
        sessions = repo.select("auth_sessions", {"user_id": user_id})
        assert len(sessions) == 2
        assert any(row["token_digest"] == hashlib.sha256(token_a.encode()).digest() for row in sessions)
        assert all(len(row["proof_digest"]) == 32 and len(row["token_digest"]) == 32 for row in sessions)
        assert all(timestamp(row["proof_valid_until"]) > timestamp(row["created_at"]) for row in sessions)
        for row in sessions:
            assert repo.one("consumed_proofs", row["proof_digest"]) is not None
            assert repo.one("auth_token_keys", row["token_digest"]) is not None

    db.run_native(inspect)


@pytest.mark.integration
@pytest.mark.anyio
async def test_parallel_requests_and_expiry(live_app) -> None:
    user_id = (1 << 51) + int(uuid4().hex[:10], 16)
    raw = launch(user_id)

    async def exchange(proof):
        async with client_for(live_app) as c:
            response = await c.post("/auth/telegram", json=payload(proof))
            return response.status_code, response.json(), c.cookies.get(COOKIE)

    same = await asyncio.gather(*(exchange(raw) for _ in range(4)))
    assert sorted(row[0] for row in same) == [200, 409, 409, 409]
    distinct = await asyncio.gather(*(exchange(launch(user_id)) for _ in range(4)))
    assert all(row[0] == 200 for row in distinct)
    ids = {row[1]["user_id"] for row in distinct + same if row[0] == 200}
    assert len(ids) == 1
    state = distinct[0][1]
    token = distinct[0][2]
    assert token
    db: YdbStore = live_app.state.registration_store

    def expire(repo: YdbRepository):
        account = repo.one("telegram_accounts", user_id)
        assert account is not None
        assert len(repo.select("users", {"id": account["user_id"]})) == 1
        assert len(repo.select("auth_sessions", {"user_id": account["user_id"]})) == 5
        now = datetime.now(UTC)
        # Direct synthetic fixture mutation, not the application repository's update path.
        decl, params = repo.parameters("auth_sessions", {
            "id": state["registration_session_id"],
            "created_at": now - timedelta(hours=25),
            "expires_at": now - timedelta(hours=1),
        })
        repo.rows(decl + " UPDATE auth_sessions SET created_at=$created_at, expires_at=$expires_at WHERE id=$id;", params)

    db.run_native(expire)
    async with client_for(live_app) as c:
        c.cookies.set(COOKIE, token)
        check_error(await c.get("/registration/state", headers=context(state)), 401, "session_invalid")
        check_error(await c.put("/registration/profile", json={"display_name": "Expired"}, headers=context(state)), 401, "session_invalid")
        assert (await c.delete("/auth/session", headers=context(state))).status_code == 200
        assert (await login(c, launch(user_id)))["user_id"] == state["user_id"]


@pytest.mark.integration
@pytest.mark.anyio
async def test_privacy_and_revocation_race(live_app, caplog, monkeypatch) -> None:
    from io import StringIO

    stream = StringIO()
    monkeypatch.setattr(LOGGER, "handlers", [logging.StreamHandler(stream)])
    caplog.set_level(logging.INFO)
    caplog.set_level(logging.WARNING, logger="httpx")
    user_id = (1 << 51) + int(uuid4().hex[:10], 16)
    raw = launch(user_id)
    name = "Synthetic private profile"
    async with client_for(live_app) as c, client_for(live_app) as other:
        state = await login(c, raw)
        token = c.cookies.get(COOKIE)
        assert token
        other.cookies.set(COOKIE, token)
        put, revoke = await asyncio.gather(
            c.put("/registration/profile", json={"display_name": name}, headers=context(state)),
            other.delete("/auth/session", headers=context(state)),
        )
        assert revoke.status_code == 200
        assert put.status_code in (200, 401)
        check_error(await c.get("/registration/state", headers=context(state)), 401, "session_invalid")
        check_error(await c.post("/auth/telegram", json=payload(raw)), 409, "telegram_init_data_replayed")
        check_error(await c.put("/registration/profile", json={"display_name": "private-invalid\nname"}, headers=context(state)), 401, "session_invalid")
    logs = stream.getvalue() + caplog.text
    for secret in (raw, TEST_KEY, token, name, str(user_id), state["user_id"], state["registration_session_id"], "synthetic-private-name"):
        assert secret not in logs

@pytest.mark.integration
@pytest.mark.anyio
async def test_rollback_does_not_consume_proof_or_create_identity(live_app, monkeypatch) -> None:

    user_id = (1 << 51) + int(uuid4().hex[:10], 16)
    raw = launch(user_id)
    original = YdbRepository.add_session

    def fail_after_flush(repo, auth):
        original(repo, auth)
        raise RuntimeError("synthetic transaction failure")

    monkeypatch.setattr(YdbRepository, "add_session", fail_after_flush)
    async with client_for(live_app) as c:
        check_error(await c.post("/auth/telegram", json=payload(raw)), 500, "internal_error")
        db: YdbStore = live_app.state.registration_store
        assert db.run_native(lambda repo: repo.one("telegram_accounts", user_id)) is None
        monkeypatch.setattr(YdbRepository, "add_session", original)
        result = await login(c, raw)
        assert result["next_step"] == "display_name"


@pytest.mark.integration
@pytest.mark.anyio
async def test_context_header_failures_do_not_clear_or_revoke(live_app) -> None:
    user_id = (1 << 51) + int(uuid4().hex[:10], 16)
    raw = launch(user_id)
    async with client_for(live_app) as c:
        state = await login(c, raw)
        token = c.cookies.get(COOKIE)
        for supplied in (None, "not-a-uuid", str(uuid4())):
            headers = {} if supplied is None else {CONTEXT_HEADER: supplied}
            check_error(await c.get("/registration/state", headers=headers), 409, "session_context_mismatch")
            check_error(await c.delete("/auth/session", headers=headers), 409, "session_context_mismatch")
        duplicate = [
            ("Origin", ORIGIN),
            (CONTEXT_HEADER, state["registration_session_id"]),
            (CONTEXT_HEADER, str(uuid4())),
        ]
        check_error(await c.get("/registration/state", headers=duplicate), 409, "session_context_mismatch")
        check_error(await c.delete("/auth/session", headers=duplicate), 409, "session_context_mismatch")
        assert c.cookies.get(COOKIE) == token
        assert (await c.get("/registration/state", headers=context(state))).json() == state
        # The same valid proof can bootstrap a fresh instance, but only with its matching cookie.
        assert (await c.post("/auth/telegram", json=payload(raw))).json() == state
        check_error(await c.post("/auth/telegram", json=payload(launch(user_id, age=301))), 401, "telegram_init_data_expired")
        assert c.cookies.get(COOKIE) == token
