from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from studgroup_api.domain.telegram_connection import ConnectionCode, ConnectionError
from studgroup_api.domain.telegram_live_prerequisites import (
    LiveConsent,
    LiveEnrollmentSnapshot,
    authorization_revision,
)

NOW = datetime(2026, 12, 13, 9, tzinfo=UTC)


def evidence(user, group):
    return LiveEnrollmentSnapshot(
        user, group, 1, 2, 2, uuid4(), group, 1, uuid4(),
        LiveConsent("university_account_storage", uuid4(), "storage-v1", "a" * 64, True, False),
        LiveConsent("university_account_access", uuid4(), "access-v1", "b" * 64, True, False),
        True, NOW + timedelta(hours=1),
    )


def test_authorization_revision_covers_both_consents_enrollment_and_account():
    user, group = uuid4(), uuid4()
    proof = evidence(user, group)
    revision = authorization_revision(proof, user, group, 1, NOW)
    assert len(revision) == 64
    assert revision == authorization_revision(proof, user, group, 1, NOW)
    changes = [
        replace(proof, account_revision=3, verified_account_revision=3),
        replace(proof, enrollment_revision=uuid4()),
        replace(proof, verification_revision=uuid4()),
        replace(proof, storage=replace(proof.storage, event_id=uuid4())),
        replace(proof, access=replace(proof.access, event_id=uuid4())),
        replace(proof, installer_entitled=False),
    ]
    assert all(authorization_revision(changed, user, group, 1, NOW) != revision for changed in changes)


@pytest.mark.parametrize("change,code", [
    ({"verified_account_revision": None}, ConnectionCode.LK_REQUIRED),
    ({"verified_account_revision": 1}, ConnectionCode.LK_REQUIRED),
    ({"verification_revision": None}, ConnectionCode.LK_REQUIRED),
    ({"enrollment_revision": None}, ConnectionCode.ENROLLMENT_REQUIRED),
    ({"enrollment_group_id": uuid4()}, ConnectionCode.ENROLLMENT_REQUIRED),
    ({"enrollment_selection_revision": 2}, ConnectionCode.ENROLLMENT_REQUIRED),
    ({"valid_until": NOW}, ConnectionCode.ENROLLMENT_REQUIRED),
    ({"storage": None}, ConnectionCode.CONSENTS_REQUIRED),
    ({"access": None}, ConnectionCode.CONSENTS_REQUIRED),
])
def test_prerequisites_fail_closed(change, code):
    user, group = uuid4(), uuid4()
    with pytest.raises(ConnectionError) as exc:
        authorization_revision(replace(evidence(user, group), **change), user, group, 1, NOW)
    assert exc.value.code == code


@pytest.mark.parametrize("flag,value", [("synthetic", True), ("current", False)])
def test_no_synthetic_or_revoked_consent(flag, value):
    user, group = uuid4(), uuid4()
    proof = evidence(user, group)
    with pytest.raises(ConnectionError) as exc:
        authorization_revision(
            replace(proof, access=replace(proof.access, **{flag: value})), user, group, 1, NOW,
        )
    assert exc.value.code == ConnectionCode.CONSENTS_REQUIRED
