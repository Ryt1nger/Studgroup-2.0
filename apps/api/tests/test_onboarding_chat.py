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
