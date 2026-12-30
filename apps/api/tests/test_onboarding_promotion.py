"""Closed pilot: preliminary chat selection must not become a permanent binding prematurely."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from studgroup_api import onboarding_boundary as boundary
from studgroup_api.application.onboarding_chat import Observation, Owner
from studgroup_api.domain.telegram_connection import Binding, Installation, Member


@pytest.fixture
def promotion(monkeypatch):
    now = datetime.now(UTC)
    owner = Owner(uuid4(), uuid4(), 1, 2, 777, "telegram:123")
    sid, attempt = uuid4(), uuid4()
    initial = Observation(owner, sid, attempt, bytes(32), now, -5, confirmed=True, checked=now)
    slot1, slot2 = SimpleNamespace(event_id=uuid4(), synthetic=False), SimpleNamespace(event_id=uuid4(), synthetic=False)
    account = SimpleNamespace(saved=True, revision=2, verified_revision=2,
                              storage=SimpleNamespace(acceptance=slot1), access=SimpleNamespace(acceptance=slot2))
    job = dict(status="succeeded", data_revision="a" * 64, verification_revision="v", enrollment_revision="e")
    proof = dict(user_id=str(owner.user_id), group_id=str(owner.group), selection_revision=owner.revision,
                 account_revision=owner.account, valid_until=now + timedelta(hours=1),
                 storage_event_id=str(slot1.event_id), access_event_id=str(slot2.event_id),
                 verification_revision="v", enrollment_revision="e")
    collection = dict(account_revision=owner.account, selection_revision=owner.revision, data_revision="a" * 64,
                      storage_event_id=str(slot1.event_id), access_event_id=str(slot2.event_id),
                      expires_at=now + timedelta(hours=1))
    state = SimpleNamespace(observation=initial, binding=None)
    records = {"personal_bootstrap_jobs": job, "client_enrollment": proof, "personal_collection": collection}
    repo = Mock()
    repo.one.side_effect = lambda table, uid: records.get(table)
    repo.university_account_state.return_value = account
    registration = Mock()
    registration.require_session.return_value = SimpleNamespace(user_id=owner.user_id)
    bot = Mock()
    bot.bot.return_value = Member("administrator", can_manage_chat=True)
    bot.member.return_value = Member("creator")
    groups = Mock()
    groups.binding.side_effect = lambda group: state.binding
    groups.epoch.return_value = 4
    def bind(group, chat, operation, epoch, valid_until):
        assert group == owner.group and chat == initial.chat and operation == initial.attempt
        assert epoch == 4 and valid_until > now
        state.binding = Binding(group, chat, operation, 1, epoch, Installation.ACTIVE)
        return state.binding
    groups.bind.side_effect = bind
    service = boundary.OnboardingBoundary(registration, bot, groups, promotion_allowed=frozenset({owner.actor}))
    service.owner = Mock(return_value=owner)
    monkeypatch.setattr(boundary, "current_task", lambda repo, uid: SimpleNamespace(institution_id="ranepa"))
    monkeypatch.setattr(boundary, "observe", lambda repo, owner: state.observation)
    monkeypatch.setattr(boundary, "persist", lambda repo, owner, row: setattr(state, "observation", row))
    monkeypatch.setattr(boundary, "validated_native", lambda store, fn: fn(repo))
    return service, state, records, bot, groups


def test_promotes_only_committed_collection_and_independent_enrollment(promotion):
    svc, state, records, bot, groups = promotion
    proof = records.pop("client_enrollment")
    assert not svc.reconcile("cookie", "context")
    groups.bind.assert_not_called()
    bot.bot.assert_not_called()
    records["client_enrollment"] = proof
    assert svc.reconcile("cookie", "context")
    assert state.binding.installation == Installation.ACTIVE
    assert svc.reconcile("cookie", "context")
    groups.bind.assert_called_once()
    bot.bot.assert_called_once()


@pytest.mark.parametrize("field,value", [("selection_revision", 99), ("data_revision", "wrong"), ("access_event_id", "wrong")])
def test_mismatching_materialization_never_binds(promotion, field, value):
    svc, _, records, bot, groups = promotion
    records["personal_collection"][field] = value
    assert not svc.reconcile("cookie", "context")
    groups.bind.assert_not_called()
    bot.bot.assert_not_called()


def test_revocation_between_observation_and_commit_prevents_promotion(promotion):
    svc, _, records, bot, groups = promotion
    def revoke(*args):
        records.pop("client_enrollment")
        return Member("creator")
    bot.member.side_effect = revoke
    assert not svc.reconcile("cookie", "context")
    groups.bind.assert_not_called()


def test_member_without_admin_cannot_register_new_chat(promotion):
    svc, state, _, bot, groups = promotion
    bot.member.return_value = Member("member")
    assert not svc.reconcile("cookie", "context")
    assert state.observation is None
    groups.bind.assert_not_called()


def test_disabled_closed_pilot_never_attempts_promotion(promotion):
    svc, _, _, bot, groups = promotion
    svc.promotion_allowed = frozenset()
    assert not svc.reconcile("cookie", "context")
    groups.bind.assert_not_called()
    bot.bot.assert_not_called()


@pytest.mark.parametrize("status", ["queued", "running", "retry_wait", "failed"])
def test_no_promotion_reads_before_personal_success(promotion, status):
    svc, _, records, bot, groups = promotion
    records["personal_bootstrap_jobs"]["status"] = status
    assert not svc.reconcile("cookie", "context")
    svc.registration.require_session.assert_called_once()
    svc.owner.assert_not_called()
    groups.binding.assert_not_called()
    bot.bot.assert_not_called()
