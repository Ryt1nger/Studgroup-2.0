from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from studgroup_api.domain.bootstrap import PersonalResult, PersonalTask, RealEnrollment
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
