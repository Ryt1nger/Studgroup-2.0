"""Real protocol shapes, fake transport and credentials. No network."""
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from pydantic import SecretStr, ValidationError
from test_telegram_connection_domain import CHAT, OTHER_CHAT, Scenario, error

from studgroup_api.adapters.telegram_bot_api import HttpsBotTransport, TelegramBotAPI
from studgroup_api.adapters.telegram_live_config import TelegramLiveSettings
from studgroup_api.adapters.telegram_live_identity import verify_live_init_data
from studgroup_api.adapters.telegram_updates import (
    MAX_UPDATE_BYTES,
    Outcome,
    TelegramUpdateHandler,
    UpdateRejected,
)
from studgroup_api.application.telegram_connection import TelegramConnectionService
from studgroup_api.domain.registration import RegistrationError
from studgroup_api.domain.telegram_connection import ConnectionCode

BOT_ID = 700001
BOT_NAME = "FixtureStudGroupBot"
# Deliberately generated fixture values, never credentials for an existing bot.
TOKEN = f"{BOT_ID}:" + "fixture_" * 5
SECRET = "fixture-secret_" * 4
NOW = datetime(2026, 12, 13, 9, tzinfo=UTC)


def configuration(**changes):
    return TelegramLiveSettings(**{
        "test_bot_enabled": True, "bot_token": SecretStr(TOKEN),
        "bot_username": BOT_NAME, "webhook_secret": SecretStr(SECRET), **changes,
    })


def member(user_id, status, **extra):
    result = {"user": {"id": user_id, "is_bot": user_id == BOT_ID}, "status": status, **extra}
    if status == "administrator":
        result.setdefault("can_manage_chat", True)
    return result


class FakeTransport:
    def __init__(self):
        self.calls = []
        self.members = {}
        self.me = {"id": BOT_ID, "username": BOT_NAME, "is_bot": True, "can_join_groups": True}
        self.fail = False

    def post(self, token, method, fields, timeout):
        assert token == TOKEN and 0 < timeout <= 3
        self.calls.append((method, fields))
        if self.fail:
            raise OSError("upstream failure " + TOKEN)
        result = self.me if method == "getMe" else self.members.get(
            (fields["chat_id"], fields["user_id"]), member(fields["user_id"], "left"),
        )
        return {"ok": True, "result": result}


def signed_init_data(**overrides):
    fields = {
        "auth_date": str(int(NOW.timestamp())), "query_id": "fixture",
        "user": json.dumps({"id": 101, "first_name": "Fixture"}),
        "signature": "fixture-signature", **overrides,
    }
    check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    key = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
    return urlencode({**fields, "hash": signature})


def test_signed_init_data_and_secret_configuration():
    cfg = configuration()
    proof = verify_live_init_data(signed_init_data(), cfg, NOW)
    assert proof.telegram_user_id == 101
    assert TOKEN not in repr(cfg) and SECRET not in repr(cfg)
    with pytest.raises(RegistrationError):
        verify_live_init_data(signed_init_data().replace("fixture-signature", "tampered"), cfg, NOW)
    with pytest.raises(RegistrationError):
        verify_live_init_data(signed_init_data(), cfg, NOW + timedelta(minutes=6))
    with pytest.raises(RegistrationError):
        verify_live_init_data(signed_init_data(), TelegramLiveSettings(), NOW)
    with pytest.raises(RegistrationError):
        verify_live_init_data(signed_init_data() + "&auth_date=1", cfg, NOW)


@pytest.mark.parametrize("changes", [
    {"bot_token": SecretStr("invalid")},
    {"bot_username": "evil.example/"},
    {"webhook_secret": SecretStr("short")},
    {"test_bot_enabled": False},
])
def test_config_rejects_bad_or_disabled_credentials(changes):
    with pytest.raises(ValidationError) as exc:
        configuration(**changes)
    assert TOKEN not in str(exc.value) and SECRET not in str(exc.value)


def test_api_is_read_only_fail_closed_and_minimal_link():
    cfg = configuration()
    fake = FakeTransport()
    api = TelegramBotAPI(cfg, fake)
    error(ConnectionCode.DEPENDENCY, lambda: api.launch_url("a" * 43))
    api.verify_identity()
    fake.members[CHAT, BOT_ID] = member(BOT_ID, "administrator")
    assert api.bot(CHAT).bot_ready
    fake.members[CHAT, 101] = member(101, "restricted", is_member=True)
    assert api.member(CHAT, 101).present
    fake.members[CHAT, 101] = member(999, "member")
    error(ConnectionCode.DEPENDENCY, lambda: api.member(CHAT, 101))
    url = urlsplit(api.launch_url("a" * 43))
    assert url.scheme == "https" and url.netloc == "t.me" and url.path == "/" + BOT_NAME
    assert parse_qs(url.query) == {"startgroup": ["a" * 43], "admin": ["manage_chat"]}
    error(ConnectionCode.DEPENDENCY, lambda: api.launch_url("invalid&admin=delete_messages"))
    fake.fail = True
    with pytest.raises(Exception) as exc:
        api.bot(CHAT)
    assert TOKEN not in str(exc.value)
    assert {method for method, _ in fake.calls} == {"getMe", "getChatMember"}


@pytest.mark.parametrize("change", [
    {"id": 999}, {"username": "OtherBot"}, {"can_join_groups": False}, {"is_bot": False},
])
def test_bot_identity_mismatch_never_enables(change):
    fake = FakeTransport()
    fake.me.update(change)
    api = TelegramBotAPI(configuration(), fake)
    error(ConnectionCode.DEPENDENCY, api.verify_identity)
    error(ConnectionCode.DEPENDENCY, lambda: api.bot(CHAT))


def start_update(token, actor=101, chat_id=CHAT, update_id=1):
    command = "/start@" + BOT_NAME
    return {"update_id": update_id, "message": {
        "date": int(NOW.timestamp()), "from": {"id": actor, "is_bot": False},
        "chat": {"id": chat_id, "type": "supergroup", "title": "Fixture chat"},
        "text": command + " " + token,
        "entities": [{"type": "bot_command", "offset": 0, "length": len(command)}],
    }}


def changed_update(kind, user_id, before, after, update_id):
    return {"update_id": update_id, kind: {
        "chat": {"id": CHAT, "type": "supergroup", "title": "Fixture"},
        "date": int(NOW.timestamp()), "old_chat_member": member(user_id, before),
        "new_chat_member": member(user_id, after),
    }}


class LiveScenario:
    def __init__(self):
        self.f = Scenario()
        self.fake = FakeTransport()
        self.api = TelegramBotAPI(configuration(), self.fake)
        self.api.verify_identity()
        self.fake.members.update({
            (CHAT, BOT_ID): member(BOT_ID, "administrator"),
            (CHAT, 101): member(101, "creator"),
            (CHAT, 102): member(102, "member"),
        })
        self.service = TelegramConnectionService(
            self.f.personal, self.f.groups, self.api, self.f.clock,
            live_enabled=True, launch_url=self.api.launch_url,
            namespace=self.api.config.namespace, token_factory=self.f.token,
        )
        self.handler = TelegramUpdateHandler(self.api.config, self.service, self.f.clock)

    def send(self, update):
        return self.handler.handle([SECRET], json.dumps(update).encode())

    def issue(self):
        issued = self.service.issue(self.f.first.session_id)
        token = parse_qs(urlsplit(issued.launch_url).query)["startgroup"][0]
        assert token not in repr(issued)
        return token

    def link(self):
        token = self.issue()
        assert self.send(start_update(token)) == Outcome.CANDIDATE
        state = self.service.state(self.f.first.session_id)
        assert state.candidate_id is not None
        return self.service.confirm(self.f.first.session_id, state.candidate_id)


def test_live_flow_addition_is_not_binding_confirm_and_later_user():
    s = LiveScenario()
    token = s.issue()
    assert s.send(changed_update("my_chat_member", BOT_ID, "left", "administrator", 100)) == Outcome.INVALIDATED
    assert s.service.state(s.f.first.session_id).status == "awaiting_bot"
    assert s.send(start_update(token, actor=102)) == Outcome.IGNORED
    assert s.send(start_update(token)) == Outcome.CANDIDATE
    assert s.send(start_update(token)) == Outcome.CANDIDATE
    assert s.send(start_update(token, chat_id=OTHER_CHAT, update_id=2)) == Outcome.IGNORED
    assert s.f.groups.binding(s.f.group) is None
    state = s.service.state(s.f.first.session_id)
    assert state.label == "Fixture chat" and state.action == "confirm"
    assert s.service.state(s.f.later.session_id).action == "wait_for_installer"
    assert s.service.confirm(s.f.first.session_id, state.candidate_id).status == "verified"
    assert s.service.verify(s.f.later.session_id).status == "verified"
    error(ConnectionCode.ALREADY_LINKED, lambda: s.service.issue(s.f.later.session_id))
    assert s.f.groups.bind_count == 1


@pytest.mark.parametrize("field,value", [
    ("sender_chat", {"id": CHAT}), ("forward_origin", {}),
    ("via_bot", {}), ("entities", []), ("text", "/start wrong"),
    ("date", 1), ("from", {"id": 101, "is_bot": True}),
    ("chat", {"type": "private", "id": 101}),
    ("chat", {"type": "supergroup", "id": CHAT, "title": "   "}),
])
def test_invalid_command_never_consumes_token(field, value):
    s = LiveScenario()
    token = s.issue()
    update = start_update(token)
    update["message"][field] = value
    assert s.send(update) == Outcome.IGNORED
    assert s.send(start_update(token, update_id=2)) == Outcome.CANDIDATE


def test_update_authentication_and_size_limits():
    s = LiveScenario()
    for headers in ([], ["wrong"], [SECRET, SECRET]):
        with pytest.raises(UpdateRejected) as exc:
            s.handler.handle(headers, b"not-json")
        assert exc.value.status == 401
    with pytest.raises(UpdateRejected) as exc:
        s.handler.handle([SECRET], b"x" * (MAX_UPDATE_BYTES + 1))
    assert exc.value.status == 413
    with pytest.raises(UpdateRejected) as exc:
        s.handler.handle([SECRET], b'{"update_id":1,"update_id":2}')
    assert exc.value.status == 400
    assert s.send({"update_id": 1, "message": {
        "chat": {"id": CHAT, "type": "supergroup"}, "text": "ordinary private message",
    }}) == Outcome.IGNORED
    assert not s.f.personal.events and not s.f.personal.starts


def test_live_departure_is_targeted_and_bot_loss_is_shared():
    s = LiveScenario()
    assert s.link().status == "verified"
    assert s.service.verify(s.f.later.session_id).status == "verified"
    s.fake.members[CHAT, 102] = member(102, "left")
    event = changed_update("chat_member", 102, "member", "left", 50)
    assert s.send(event) == Outcome.INVALIDATED
    assert s.send(event) == Outcome.INVALIDATED
    assert s.service.state(s.f.first.session_id).status == "verified"
    assert s.service.state(s.f.later.session_id).status != "verified"
    s.fake.members[CHAT, BOT_ID] = member(BOT_ID, "member")
    assert s.send(changed_update("my_chat_member", BOT_ID, "administrator", "member", 51)) == Outcome.INVALIDATED
    assert s.service.state(s.f.first.session_id).status == "connection_lost"
    error(ConnectionCode.RIGHTS, lambda: s.service.verify(s.f.first.session_id))
    s.fake.members[CHAT, BOT_ID] = member(BOT_ID, "left")
    assert s.send(changed_update("my_chat_member", BOT_ID, "member", "left", 52)) == Outcome.INVALIDATED
    error(ConnectionCode.BOT_MISSING, lambda: s.service.verify(s.f.first.session_id))
    s.fake.members[CHAT, BOT_ID] = member(BOT_ID, "administrator")
    assert s.service.verify(s.f.first.session_id).status == "verified"
    assert s.f.groups.binding(s.f.group).chat_id == CHAT
    assert s.f.groups.bind_count == 1


def test_live_mode_rejects_synthetic_binding():
    s = LiveScenario()
    s.f.link()
    error(ConnectionCode.DEPENDENCY, lambda: s.service.state(s.f.first.session_id))
    error(ConnectionCode.DEPENDENCY, lambda: s.service.verify(s.f.first.session_id))


def test_live_recovery_does_not_repeat_existing_commit():
    s = LiveScenario()
    token = s.issue()
    s.send(start_update(token))
    state = s.service.state(s.f.first.session_id)
    s.f.groups.fail_bind_after = True
    error(ConnectionCode.DEPENDENCY, lambda: s.service.confirm(s.f.first.session_id, state.candidate_id))
    assert s.service.verify(s.f.later.session_id).status == "verified"
    assert s.f.groups.bind_count == 1



def test_pending_live_operation_loses_rights_before_commit():
    s = LiveScenario()
    token = s.issue()
    s.send(start_update(token))
    state = s.service.state(s.f.first.session_id)
    s.f.groups.fail_bind_before = True
    error(ConnectionCode.DEPENDENCY, lambda: s.service.confirm(s.f.first.session_id, state.candidate_id))
    s.fake.members[CHAT, BOT_ID] = member(BOT_ID, "member")
    error(ConnectionCode.RIGHTS, lambda: s.service.verify(s.f.first.session_id))
    assert s.f.groups.binding(s.f.group) is None
    assert s.issue() != token


def test_expired_pending_can_resolve_even_when_telegram_unavailable():
    s = LiveScenario()
    token = s.issue()
    s.send(start_update(token))
    state = s.service.state(s.f.first.session_id)
    s.f.groups.fail_bind_before = True
    error(ConnectionCode.DEPENDENCY, lambda: s.service.confirm(s.f.first.session_id, state.candidate_id))
    s.f.clock.now += timedelta(minutes=11)
    s.fake.fail = True
    error(ConnectionCode.EXPIRED, lambda: s.service.verify(s.f.first.session_id))
    assert s.f.groups.binding(s.f.group) is None
    assert s.issue() != token


@pytest.mark.parametrize("http_status,payload", [
    (200, b'{"ok":true,"result":{}}'),
    (301, b"redirect"),
    (429, b"rate limit"),
    (200, b'{"ok":true,"ok":false}'),
    (200, b"x" * 65537),
])
def test_https_transport_fixed_host_and_bounded_response(monkeypatch, http_status, payload):
    calls = []

    class Response:
        status = http_status

        def read(self, length):
            assert length == 65537
            return payload[:length]

    class Connection:
        def __init__(self, host, *, timeout, context):
            assert host == "api.telegram.org" and timeout == 1
            assert context.check_hostname and context.verify_mode != 0

        def request(self, method, path, body, headers):
            assert method == "POST"
            assert path == f"/bot{TOKEN}/getMe"
            assert body == b"{}"
            calls.append("request")

        def getresponse(self):
            return Response()

        def close(self):
            calls.append("closed")

    monkeypatch.setattr("http.client.HTTPSConnection", Connection)
    transport = HttpsBotTransport()
    if http_status == 200 and payload == b'{"ok":true,"result":{}}':
        assert transport.post(TOKEN, "getMe", {}, 1) == {"ok": True, "result": {}}
    else:
        error(ConnectionCode.DEPENDENCY, lambda: transport.post(TOKEN, "getMe", {}, 1))
    assert calls == ["request", "closed"]
    error(ConnectionCode.DEPENDENCY, lambda: transport.post(TOKEN, "setWebhook", {}, 1))
    assert calls == ["request", "closed"]


def test_startup_identity_has_separate_bounded_timeout_and_still_verifies():
    class StartupTransport(FakeTransport):
        def post(self, token, method, fields, timeout):
            assert token == TOKEN
            if method == "getMe":
                assert timeout == 8.0
                return {"ok": True, "result": self.me}
            return super().post(token, method, fields, timeout)

    fake = StartupTransport()
    api = TelegramBotAPI(configuration(), fake)
    api.verify_identity(startup=True)
    fake.members[CHAT, BOT_ID] = member(BOT_ID, "administrator")
    assert api.bot(CHAT).bot_ready
    fake.me["username"] = "OtherBot"
    error(ConnectionCode.DEPENDENCY, lambda: api.verify_identity(startup=True))
    error(ConnectionCode.DEPENDENCY, lambda: api.bot(CHAT))
