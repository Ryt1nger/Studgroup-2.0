"""Private challenge, source receipts and ownership fences. No external traffic."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from time import monotonic
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_registration_domain import TEST_KEY, proof_fields, signed

from studgroup_api.adapters.admin_diagnostics import Code, Config, Notice
from studgroup_api.application import lease_guard as guard
from studgroup_api.domain.bootstrap import BootstrapFailure
from studgroup_api.manual.ranepa_manual_captcha import Challenge, ManualBridge, coordinates
from studgroup_api.manual.routes import router
from studgroup_api.staging_targets import PILOT_ORIGIN


def test_one_owner_one_open_expired_and_replayed_actions_denied():
    async def scenario():
        bridge = ManualBridge()
        uid = uuid4()
        item = Challenge(asyncio.get_running_loop(), monotonic() + 10, "image")
        bridge.active[uid] = item
        state = dict(id=str(uid), digest="owner", action="state")
        with ThreadPoolExecutor(max_workers=8) as pool:
            opened = list(filter(None, pool.map(bridge.handle, [state] * 100)))
        assert len(opened) == 1
        cancel = dict(state, action="cancel", access=opened[0]["access"], frame=0)
        assert not bridge.handle(dict(cancel, digest="different"))
        assert not bridge.handle(dict(cancel, access="wrong"))
        task = asyncio.create_task(asyncio.to_thread(bridge.handle, cancel))
        _, response = await asyncio.wait_for(item.actions.get(), timeout=1)
        response.set_result({"status": "cancelled"})
        assert (await task)["status"] == "cancelled"
        assert not bridge.handle(cancel)
        item.deadline = monotonic() - 1
        item.key = ""
        assert not bridge.handle(state)
    asyncio.run(scenario())


def test_owner_route_checks_signature_before_private_ipc(monkeypatch):
    monkeypatch.setattr(Config, "from_env", lambda: Config(TEST_KEY, 77))
    app = FastAPI()
    app.include_router(router)
    app.state.controls = Mock(return_value={"frame": 1})
    path = f"/manual/{uuid4()}/state"
    now = datetime.now(UTC)
    with TestClient(app, base_url=PILOT_ORIGIN, headers={"origin": PILOT_ORIGIN}) as client:
        for value in ("invalid", signed(proof_fields(78, now)), signed(proof_fields(77))):
            assert client.post(path, json={"init_data": value}).status_code == 404
        app.state.controls.assert_not_called()
        value = signed(proof_fields(77, now))
        res = client.post(path, json={"init_data": value})
        assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
        assert value not in str(app.state.controls.call_args)
        assert client.post(path, headers={"origin": "https://example.invalid"},
                           json={"init_data": value}).status_code == 404
    assert not coordinates([1, 0, float("nan"), 0])
    assert not coordinates([1, -0.01, 0, 0])
    assert coordinates([0, 0.1, 0.9, 0.6])
    with pytest.raises(ValueError):
        Notice(Code.API_STARTED, challenge=uuid4())


def test_heartbeat_cancels_only_lost_browser(monkeypatch):
    monkeypatch.setattr(guard, "LEASE_SECONDS", 0.06)
    stopped = asyncio.Event()
    calls = []

    async def collection():
        try:
            await guard.check_lease(True)
            await asyncio.sleep(2)
        finally:
            stopped.set()

    def renew(waiting):
        calls.append(waiting)
        return len(calls) < 5

    with guard.lease_guard(renew), pytest.raises(BootstrapFailure, match="authorization_changed"):
        asyncio.run(guard.guarded(collection))
    assert stopped.is_set() and calls == [False, True, True, True, True]


def test_private_button_contains_only_a_single_use_reference(monkeypatch):
    from studgroup_api.adapters import admin_diagnostics as diag
    calls = []
    config = Config("123:" + "x" * 30, 42)

    def send(cfg, method, fields):
        assert cfg is config
        calls.append((method, fields))
        return {"result": {"id": 123, "is_bot": True, "username": "stgp_bot"}}

    monkeypatch.setattr(diag, "post", send)
    challenge = uuid4()
    diag.Publisher(config)._send(Notice(Code.CAPTCHA_WAITING, challenge=challenge))
    assert [op for op, _ in calls] == ["getMe", "sendMessage"]
    msg = calls[-1][1]
    assert msg["chat_id"] == 42 and msg["protect_content"] is True
    assert msg["reply_markup"]["inline_keyboard"] == [[{
        "text": "Пройти CAPTCHA", "web_app": {"url": f"{PILOT_ORIGIN}/api/manual/{challenge}"}
    }]]
    assert config.token not in str(msg) and "init_data" not in str(msg)


@pytest.mark.parametrize("case", ["before", "after", "no_cookie", "rejected", "restored",
                                  "expired", "late_captcha", "invisible", "bad_http"])
def test_check_login_waits_for_server_on_original_page(case):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from studgroup_api.adapters.ranepa_access import CABINET_URL
    from studgroup_api.adapters.ranepa_registration import check_login
    from studgroup_api.domain.registration import RegistrationCode, RegistrationError
    from studgroup_api.domain.university_account import Credentials

    events = []
    page = MagicMock()
    page.url = "about:blank"
    page.state = "login"
    submitted = False

    async def goto(url, **kwargs):
        events.append("navigate")
        page.url = CABINET_URL
        if not submitted:
            if case == "before" and "human" not in events:
                page.state = "challenge"
            elif case == "restored":
                page.state = "private"
            else:
                page.state = "login"
        elif case == "late_captcha" and "human" not in events:
            page.state = "challenge"
        elif case == "no_cookie":
            page.state = "login"
        else:
            page.state = "private"
        return SimpleNamespace(status=503 if case == "bad_http" and submitted else 200)

    async def submit(**kwargs):
        nonlocal submitted
        assert not submitted
        events.append("submit")
        submitted = True
        page.state = "private" if case in {"before", "expired", "late_captcha"} else "challenge"

    async def manual(raw):
        assert raw is page and page.state == "challenge" and "closed" not in events
        events.append("human")
        page.state = "denied" if case == "rejected" else ("private" if submitted else "login")

    async def verified(raw, reused):
        assert raw is page and page.state == "private" and events[-1] == "navigate"
        assert reused == (case == "restored")
        events.append("verified")

    @asynccontextmanager
    async def browser():
        try:
            yield page
        finally:
            events.append("closed")

    page.goto = goto
    page.title = AsyncMock(return_value="")
    page.content = AsyncMock(return_value="")
    page.wait_for_timeout = AsyncMock()
    body, pwd, avatar = MagicMock(), MagicMock(), MagicMock()
    body.inner_text = AsyncMock(side_effect=lambda **kw: {
        "challenge": "Captcha", "denied": "Неверный пароль", "private": "Личный кабинет", "login": "Логин"
    }[page.state])
    pwd.count = AsyncMock(side_effect=lambda: int(page.state in {"denied", "login"}))
    pwd.fill = AsyncMock()
    pwd.first.is_visible = AsyncMock(side_effect=lambda: page.state == "login")
    avatar.first.is_visible = AsyncMock(side_effect=lambda: page.state == "private" and case != "invisible")
    page.locator.side_effect = lambda name: {
        "body": body, 'input[type="password"]': pwd, ".mobile-header__avatar": avatar
    }[name]
    page.get_by_placeholder.return_value.fill = AsyncMock()
    page.get_by_role.return_value.click = submit
    kwargs = dict(manual=manual, verified=verified, restored=case in {"restored", "expired"})
    creds = Credentials("test-only", "test-only-password")
    if case in {"invisible", "no_cookie", "rejected", "bad_http"}:
        with pytest.raises(RegistrationError) as err:
            check_login(browser, creds, **kwargs)
        assert err.value.code == (RegistrationCode.LK_REJECTED if case == "rejected" else RegistrationCode.LK_UNAVAILABLE)
        assert "verified" not in events
    else:
        check_login(browser, creds, **kwargs)
        assert events[-2:] == ["verified", "closed"]
    assert events.count("closed") == 1
    assert events.count("submit") == int(case != "restored")
    assert events.count("human") == int(case not in {"restored", "expired"})
    if case == "before":
        assert events.index("human") < events.index("submit")


def test_png_guard_from_legacy():
    from studgroup_api.manual.ranepa_manual_captcha import _b64
    for invalid in [b"", b"not an image" * 100, b"\x89PNG\r\n\x1a\n" + bytes(900000)]:
        with pytest.raises(ValueError):
            _b64(invalid)


@pytest.mark.parametrize("outcome", ["cancel", "move", "expire", "lost"])
def test_worker_waits_for_human_and_discards_challenge(monkeypatch, outcome):
    from unittest.mock import AsyncMock

    from studgroup_api.manual import ranepa_manual_captcha as module

    published, renewals = [], []
    page = object()
    widget = object()
    monkeypatch.setattr(module, "TTL", 0.1 if outcome == "expire" else 3)
    monkeypatch.setattr(Config, "from_env", lambda: Config(TEST_KEY, 77))
    monkeypatch.setattr(module, "_region", AsyncMock(return_value=widget))
    monkeypatch.setattr(module, "_capture", AsyncMock(return_value="challenge"))
    monkeypatch.setattr(module, "_visible", AsyncMock(side_effect=[True, False, False]))
    move = AsyncMock()
    monkeypatch.setattr(module, "_move", move)
    monkeypatch.setattr(module, "publish", lambda code, **kw: published.append((code, kw)))

    async def scenario():
        bridge = ManualBridge()
        with guard.lease_guard(lambda flag: renewals.append(flag) or outcome != "lost" or len(renewals) <= 2):
            work = asyncio.create_task(guard.guarded(lambda: bridge.offer_manual_captcha(page)))
            async with asyncio.timeout(2):
                while not published:
                    await asyncio.sleep(0.001)
            identifier = published[0][1]["challenge"]
            state = {"id": str(identifier), "action": "state", "digest": "owner"}
            data = bridge.handle(state)
            assert not work.done() and data["screenshot"] == "challenge"
            if outcome == "expire":
                with pytest.raises(BootstrapFailure, match="captcha_expired"):
                    await work
                assert published[-1][0] == Code.CAPTCHA_TIMEOUT
            else:
                drag = [0.2, 0.3, 0.4, 0.5]
                action = "cancel" if outcome == "cancel" else "move"
                response = await asyncio.to_thread(bridge.handle, dict(
                    state, action=action, frame=data["frame"], access=data["access"], drag=drag))
                if outcome == "move":
                    await work
                    assert response == {"status": "submitted"}
                    move.assert_awaited_once_with(page, widget, drag)
                    assert renewals[-1] is False
                else:
                    with pytest.raises(BootstrapFailure, match="captcha_cancelled|authorization_changed"):
                        await work
                    move.assert_not_called()
            assert not bridge.active and not bridge.handle(state)
            assert all(code != Code.LK_AUTH_SUCCESS for code, _ in published)
    asyncio.run(scenario())


def test_session_uses_separate_authenticated_binding_and_expires():
    import json
    from dataclasses import replace
    from datetime import timedelta

    from test_registration_api import TEST_LK_KEYRING

    from studgroup_api.adapters.university_account_crypto import ClientKeyProvider, EnvelopeCipher
    from studgroup_api.application.lk_worker import Access, cookie_state, restored_storage_state
    from studgroup_api.domain.university_account import AccountError, AuthorizedContext, Credentials

    context = AuthorizedContext(uuid4(), "ranepa", uuid4(), uuid4(), 1)
    cipher = EnvelopeCipher(ClientKeyProvider(TEST_LK_KEYRING.get_secret_value(), environment="staging"))
    credentials = cipher.seal(Credentials("test-account", "local-test-password"), context, 1)
    access = Access(context, credentials, 1, str(uuid4()), str(uuid4()), None)
    expiry = datetime.now(UTC) + timedelta(hours=1)
    cookies = [{"domain": "my.ranepa.ru", "name": "session", "value": "cookie-sentinel"}]
    state = cookie_state({"cookies": cookies + [dict(cookies[0], domain="elsewhere.test")], "origins": ["hidden"]})
    assert state == {"cookies": cookies, "origins": []}
    envelope = cipher.seal_session(json.dumps(state).encode(), access.scope(expiry, "staging"))
    with pytest.raises(AccountError):
        cipher.open(envelope, context, 1)
    with pytest.raises(AccountError):
        cipher.open_session(credentials, access.scope(expiry, "staging"))
    row = dict(user_id=str(context.user_id), expires_at=expiry, selection_revision=1, account_revision=1,
               storage_event_id=access.storage_id, access_event_id=access.access_id,
               kek_id=envelope.wrapped_key.key_id, kek_version=envelope.wrapped_key.key_version,
               wrapped_nonce=envelope.wrapped_key.nonce, wrapped_dek=envelope.wrapped_key.ciphertext,
               nonce=envelope.nonce, ciphertext=envelope.ciphertext)
    assert restored_storage_state(replace(access, saved=row), cipher) == state
    for changes in (dict(account_revision=2), dict(user_id=str(uuid4())), dict(selection_revision=2),
                    dict(access_event_id=str(uuid4())), dict(expires_at=expiry + timedelta(days=1)),
                    dict(expires_at=expiry - timedelta(hours=2)), dict(ciphertext=bytes(42))):
        assert restored_storage_state(replace(access, saved={**row, **changes}), cipher) is None


def test_manual_preview_is_bound_to_original_widget_and_consumes_answer(monkeypatch):
    from unittest.mock import AsyncMock

    from studgroup_api.manual import ranepa_manual_captcha as module

    published = []
    page, region = object(), object()
    halves = ("left-sample", "right-sample")
    monkeypatch.setattr(Config, "from_env", lambda: Config(TEST_KEY, 77))
    monkeypatch.setattr(module, "_region", AsyncMock(return_value=region))
    monkeypatch.setattr(module, "_capture", AsyncMock(return_value="challenge"))
    monkeypatch.setattr(module, "_visible", AsyncMock(return_value=True))
    monkeypatch.setattr(module, "_bounds", AsyncMock())
    monkeypatch.setattr(module, "preview", AsyncMock(return_value=halves))
    apply = AsyncMock(return_value=True)
    monkeypatch.setattr(module, "_apply_manual_rotation", apply)
    monkeypatch.setattr(module, "publish", lambda code, **kw: published.append((code, kw)))

    async def scenario():
        bridge = ManualBridge()
        with guard.lease_guard(lambda flag: True):
            task = asyncio.create_task(guard.guarded(lambda: bridge.offer_manual_captcha(page)))
            async with asyncio.timeout(2):
                while not published:
                    await asyncio.sleep(.001)
            state = {"id": str(published[0][1]["challenge"]), "action": "state", "digest": "owner"}
            data = bridge.handle(state)
            assert (data["left"], data["right"]) == halves and 0 < data["expires_in"] <= module.TTL
            answer = dict(state, action="answer", frame=0, access=data["access"], angle_left=90, angle_right=180)
            assert not bridge.handle(dict(answer, angle_left=-1))
            assert not bridge.handle(dict(answer, angle_right=360))
            assert not bridge.handle(dict(answer, angle_right=True))
            assert not bridge.handle(dict(answer, action="move", drag=[0.1, 0.1, 0.2, 0.2]))
            apply.assert_not_awaited()
            assert await asyncio.to_thread(bridge.handle, answer) == {"status": "submitted"}
            await task
            apply.assert_awaited_once_with(page, region, (90, 180), halves)
            assert not bridge.handle(answer)
            assert [event for event, _ in published] == [Code.CAPTCHA_WAITING]
    asyncio.run(scenario())


def test_changed_images_block_even_valid_owner_positions(monkeypatch):
    from unittest.mock import AsyncMock

    from studgroup_api.manual import owner_controls

    monkeypatch.setattr(owner_controls, "_read_original_halves", AsyncMock(return_value=("new", "right")))
    page = Mock()
    assert not asyncio.run(owner_controls._apply_manual_rotation(
        page, object(), (90, 180), ("old", "right")))
    page.mouse.move.assert_not_called()


def test_region_rejects_ambiguous_widget_instead_of_retrying(monkeypatch):
    from unittest.mock import AsyncMock

    from studgroup_api.manual import ranepa_manual_captcha as module

    monkeypatch.setattr(module, "trusted_origin", lambda url: True)
    page = Mock(url="https://my.ranepa.ru/lk/login")
    region = page.locator.return_value.filter.return_value
    region.first.wait_for = AsyncMock()
    region.evaluate_all = AsyncMock(return_value=[1, 2])
    with pytest.raises(BootstrapFailure, match="captcha_widget_unsupported") as error:
        asyncio.run(module._region(page))
    assert not error.value.retryable
    region.nth.assert_not_called()
    region.evaluate_all.return_value = [1]
    selected = object()
    region.nth.return_value.element_handle = AsyncMock(return_value=selected)
    assert asyncio.run(module._region(page)) is selected
    region.nth.assert_called_once_with(1)
