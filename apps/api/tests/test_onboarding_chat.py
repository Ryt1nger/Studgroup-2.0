from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from studgroup_api.application.onboarding_chat import OnboardingChat, Owner
from studgroup_api.domain.telegram_connection import ConnectionError, Member, StartEvent


@pytest.fixture
def scenario():
    sid = uuid4()
    owner = Owner(uuid4(), uuid4(), 1, 2, 777, "telegram:123")
    state = SimpleNamespace(row=None, now=datetime.now(UTC))

    def tx(session, callback):
        assert session == sid
        return callback(owner, state.row, lambda row: setattr(state, "row", row))

    bot = Mock()
    bot.bot.return_value = Member("administrator", can_manage_chat=True)
    bot.member.return_value = Member("administrator")
    bot.launch_url.side_effect = lambda token: token
    groups = Mock()
    groups.binding.return_value = None
    svc = OnboardingChat(tx, bot, groups, lambda: state.now)
    issue = svc.issue(sid)
    event = StartEvent(owner.namespace, 77, issue.launch_url, owner.actor, -1, "group", "Chat")
    return svc, state, sid, event, bot, groups


def test_preliminary_observation_does_not_bind_or_grant(scenario):
    svc, state, sid, event, bot, groups = scenario
    assert svc.state(sid).action == "await_bot"
    state.row = state.row.claim(event, state.now)
    assert state.row.claim(event, state.now) is None
    view = svc.state(sid)
    assert view.action == "confirm"
    assert svc.confirm(sid, view.candidate_id).status == "verified"
    assert svc.state(sid).status == "verified"
    state.now += timedelta(minutes=6)
    assert svc.state(sid).action == "verify"
    bot.bot.return_value = Member("left")
    with pytest.raises(ConnectionError):
        svc.verify(sid)
    assert {call[0] for call in groups.mock_calls} == {"binding"}


def test_wrong_actor_replay_and_wrong_chat(scenario):
    from dataclasses import replace
    svc, state, sid, event, bot, groups = scenario
    for invalid in [replace(event, actor_id=999), replace(event, forwarded=True),
                    replace(event, namespace="telegram:999"), replace(event, token="invalid")]:
        assert state.row.claim(invalid, state.now) is None
    assert state.row.claim(event, state.now + timedelta(minutes=11)) is None
    state.row = state.row.claim(event, state.now)
    groups.binding.return_value = SimpleNamespace(chat_id=-55)
    with pytest.raises(ConnectionError):
        svc.confirm(sid, state.row.attempt)
    bot.bot.assert_not_called()


@pytest.mark.parametrize("role", ["member", "left", "restricted"])
def test_insufficient_bot_rights(scenario, role):
    svc, state, sid, event, bot, _ = scenario
    state.row = state.row.claim(event, state.now)
    bot.bot.return_value = Member(role)
    with pytest.raises(ConnectionError):
        svc.confirm(sid, state.row.attempt)
    assert not state.row.confirmed


def test_existing_group_needs_membership_only(scenario):
    svc, state, sid, event, bot, groups = scenario
    groups.binding.return_value = SimpleNamespace(chat_id=-55)
    bot.member.return_value = Member("member")
    assert svc.state(sid).action == "verify"
    assert svc.verify(sid).status == "verified"
    bot.member.assert_called_once_with(-55, event.actor_id)


def test_real_admission_needs_current_independent_enrollment_and_matching_chat():
    from studgroup_api.application.client_admission import fresh_chat, valid_enrollment

    now = datetime.now(UTC)
    uid, group = uuid4(), uuid4()
    storage = SimpleNamespace(event_id=uuid4(), synthetic=False)
    access = SimpleNamespace(event_id=uuid4(), synthetic=False)
    account = SimpleNamespace(saved=True, revision=2, verified_revision=2,
                              storage=SimpleNamespace(acceptance=storage),
                              access=SimpleNamespace(acceptance=access))
    job = dict(verification_revision="v", enrollment_revision="e")
    proof = dict(user_id=str(uid), group_id=str(group), selection_revision=1, account_revision=2,
                 valid_until=now + timedelta(minutes=1), storage_event_id=str(storage.event_id),
                 access_event_id=str(access.event_id), **job)
    assert valid_enrollment(proof, job, account, uid, group, 1, now)
    for invalid in [None, dict(proof, valid_until=now), dict(proof, enrollment_revision="other"),
                    dict(proof, account_revision=3), dict(proof, access_event_id=str(uuid4()))]:
        assert not valid_enrollment(invalid, job, account, uid, group, 1, now)
    access.synthetic = True
    assert not valid_enrollment(proof, job, account, uid, group, 1, now)
    chat = dict(user_id=str(uid), group_id=str(group), selection_revision=1, account_revision=2,
                bot_namespace="telegram:123", confirmed=True, checked_at=now, chat_id=-5)
    assert fresh_chat(chat, "telegram:123", uid, group, 1, 2, -5, now)
    assert not fresh_chat(chat, "telegram:123", uid, group, 1, 2, -6, now)
    assert not fresh_chat(chat, "telegram:123", uid, group, 1, 2, -5, now + timedelta(minutes=5))


def test_issue_keeps_auth_and_owner_checks_without_a_preflight(monkeypatch):
    from studgroup_api import onboarding_boundary as boundary

    auth = SimpleNamespace(id=uuid4(), user_id=uuid4())
    registration, bot, groups, repo = Mock(), Mock(), Mock(), Mock()
    registration.require_session.return_value = auth
    groups.binding.return_value = None
    repo.one.return_value = None
    service = boundary.OnboardingBoundary(registration, bot, groups)
    owner = Owner(auth.user_id, uuid4(), 1, 2, 777, "telegram:123")
    monkeypatch.setattr(service, "owner", Mock(return_value=owner))
    monkeypatch.setattr(boundary, "validated_native", lambda _, work: work(repo))
    persist = Mock()
    monkeypatch.setattr(boundary, "persist", persist)
    chat, sid = service.for_request("test", str(auth.id))
    chat.issue(sid)
    assert registration.require_session.call_count == 2
    persist.assert_called_once()
    bot.bot.assert_not_called()
    bot.member.assert_not_called()
    registration.require_session.return_value = SimpleNamespace(id=uuid4())
    with pytest.raises(ConnectionError):
        chat.issue(sid)
    persist.assert_called_once()
