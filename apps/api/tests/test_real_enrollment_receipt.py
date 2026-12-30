from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from studgroup_api.domain.bootstrap import (
    PersonalLease,
    PersonalResult,
    PersonalTask,
    RealEnrollment,
)
from studgroup_api.domain.university_account import (
    CLIENT_DOCUMENTS,
    AccountState,
    ConsentEvent,
    ConsentSlot,
    ConsentStatus,
)
from studgroup_api.storage.bootstrap_ydb import real_enrollment_row


@pytest.fixture
def scenario():
    now = datetime.now(UTC)
    task = PersonalTask(uuid4(), uuid4(), "ranepa", 3, 2)
    session = uuid4()

    def event(doc):
        return ConsentEvent(
            uuid4(), task.user_id, task.institution_id, session, doc.purpose,
            doc.version, doc.digest, "accepted", now - timedelta(minutes=1),
            uuid4(), synthetic=False,
        )

    storage, access = (event(doc) for doc in CLIENT_DOCUMENTS)
    account = AccountState(
        revision=task.account_revision, saved=True,
        storage=ConsentSlot(ConsentStatus.ACCEPTED, storage),
        access=ConsentSlot(ConsentStatus.ACCEPTED, access),
    )
    proof = RealEnrollment(task.user_id, task.account_revision, "БИ-123", task.selection_version,
                           storage.event_id, access.event_id, now)
    result = PersonalResult("data", "verified", "enrolled", task.group_id,
                            True, True, True, proof)
    return task, result, account, now


def test_real_enrollment_binds_current_generation(scenario):
    task, result, account, now = scenario
    row = real_enrollment_row(task, result, account, "би-123", now)
    assert row is not None
    assert row["user_id"] == str(task.user_id)
    assert row["group_id"] == str(task.group_id)
    assert row["selection_revision"] == task.selection_version
    assert row["account_revision"] == task.account_revision
    assert row["valid_until"] == now + timedelta(hours=24)
    assert row["enrollment_revision"] == result.enrollment_revision


def test_real_enrollment_rejects_synthetic_and_stale_evidence(scenario):
    task, result, account, now = scenario
    proof = result.real_enrollment
    assert proof is not None
    for invalid in (
        None,
        replace(proof, user_id=uuid4()),
        replace(proof, account_revision=1),
        replace(proof, selection_version=2),
        replace(proof, observed_group_code="БИ-124"),
        replace(proof, observed_group_code="invalid!"),
        replace(proof, storage_event_id=uuid4()),
        replace(proof, access_event_id=uuid4()),
        replace(proof, observed_at=now - timedelta(minutes=2)),
        replace(proof, observed_at=now + timedelta(seconds=1)),
        replace(proof, observed_at=now.replace(tzinfo=None)),
    ):
        assert real_enrollment_row(task, replace(result, real_enrollment=invalid),
                                   account, "БИ-123", now) is None
    storage = account.storage.acceptance
    assert storage is not None
    synthetic = replace(account, storage=ConsentSlot(
        ConsentStatus.ACCEPTED, replace(storage, synthetic=True),
    ))
    assert real_enrollment_row(task, result, synthetic, "БИ-123", now) is None


@pytest.mark.parametrize("authoritative", [False, True])
def test_real_queue_never_writes_synthetic_prerequisites(scenario, monkeypatch, authoritative):
    from studgroup_api.storage import bootstrap_ydb

    task, result, account, now = scenario
    repo = Mock()
    repo.consent_version = None
    repo.get_group_selection.return_value = SimpleNamespace(group=SimpleNamespace(group_code="БИ-123"))
    repo.university_account_state.return_value = account
    repo.parameters.return_value = ("", {})
    monkeypatch.setattr(bootstrap_ydb, "validated", lambda store, callback: callback(repo))
    monkeypatch.setattr(bootstrap_ydb, "current_task", lambda repo, user: task)
    monkeypatch.setattr(bootstrap_ydb.PersonalQueue, "_owns", staticmethod(lambda repo, lease, now: True))
    update = Mock()
    monkeypatch.setattr(bootstrap_ydb, "update_job", update)
    queue = bootstrap_ydb.PersonalQueue(Mock())
    lease = PersonalLease(task, uuid4(), 1)
    if not authoritative:
        result = replace(result, real_enrollment=None)
    assert queue.succeed(lease, result, now) is authoritative
    if authoritative:
        assert repo.insert.call_args.args[0] == "client_enrollment"
        assert update.call_args.kwargs["status"] == "succeeded"
    else:
        repo.insert.assert_not_called()
        assert update.call_args.kwargs["status"] == "failed"
        assert update.call_args.kwargs["error_code"] == "invalid_result"
    assert all("telegram_synthetic_prerequisites" not in str(call) for call in repo.mock_calls)
