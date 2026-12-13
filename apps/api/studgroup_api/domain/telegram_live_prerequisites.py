"""Trusted LK evidence contract for the real test-bot boundary.

No lookup or public writer here. The LK owner must resolve this snapshot in
the same serializable personal transaction as the authenticated selection.
"""
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID

from studgroup_api.domain.telegram_connection import ConnectionCode, ConnectionError


@dataclass(frozen=True)
class LiveConsent:
    purpose: str
    event_id: UUID
    version: str
    document_sha256: str
    current: bool
    synthetic: bool


@dataclass(frozen=True)
class LiveEnrollmentSnapshot:
    user_id: UUID
    group_id: UUID
    selection_revision: int
    account_revision: int
    verified_account_revision: int | None
    verification_revision: UUID | None
    enrollment_group_id: UUID | None
    enrollment_selection_revision: int | None
    enrollment_revision: UUID | None
    storage: LiveConsent | None
    access: LiveConsent | None
    installer_entitled: bool
    valid_until: datetime


def consent_tuple(consent: LiveConsent | None, purpose: str) -> tuple[str, str, str]:
    if (
        not isinstance(consent, LiveConsent)
        or consent.purpose != purpose or consent.current is not True or consent.synthetic is not False
        or not isinstance(consent.event_id, UUID)
        or not isinstance(consent.version, str)
        or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", consent.version)
        or not isinstance(consent.document_sha256, str)
        or not re.fullmatch(r"[0-9a-f]{64}", consent.document_sha256)
    ):
        raise ConnectionError(ConnectionCode.CONSENTS_REQUIRED)
    return str(consent.event_id), consent.version, consent.document_sha256


def authorization_revision(
    snapshot: LiveEnrollmentSnapshot, user_id: UUID, group_id: UUID,
    selection_revision: int, now: datetime,
) -> str:
    if not isinstance(snapshot, LiveEnrollmentSnapshot):
        raise ConnectionError(ConnectionCode.DEPENDENCY)
    if snapshot.user_id != user_id:
        raise ConnectionError(ConnectionCode.DEPENDENCY)
    storage = consent_tuple(snapshot.storage, "university_account_storage")
    access = consent_tuple(snapshot.access, "university_account_access")
    if storage[0] == access[0]:
        raise ConnectionError(ConnectionCode.CONSENTS_REQUIRED)
    if (
        type(snapshot.account_revision) is not int or snapshot.account_revision <= 0
        or type(snapshot.verified_account_revision) is not int
        or snapshot.verified_account_revision != snapshot.account_revision
        or not isinstance(snapshot.verification_revision, UUID)
    ):
        raise ConnectionError(ConnectionCode.LK_REQUIRED)
    if (
        snapshot.group_id != group_id or snapshot.selection_revision != selection_revision
        or snapshot.enrollment_group_id != group_id
        or snapshot.enrollment_selection_revision != selection_revision
        or not isinstance(snapshot.enrollment_revision, UUID)
        or not isinstance(snapshot.valid_until, datetime)
        or snapshot.valid_until.utcoffset() is None or now >= snapshot.valid_until
    ):
        raise ConnectionError(ConnectionCode.ENROLLMENT_REQUIRED)
    if type(snapshot.installer_entitled) is not bool:
        raise ConnectionError(ConnectionCode.DEPENDENCY)
    # Canonical serialization of revision identifiers only, never credentials,
    # account contents, session cookie, Telegram token, or consent text.
    values = [
        str(user_id), str(group_id), selection_revision, snapshot.account_revision,
        str(snapshot.verification_revision), str(snapshot.enrollment_revision),
        storage, access, snapshot.valid_until.astimezone(UTC).isoformat(),
        snapshot.installer_entitled,
    ]
    return sha256(json.dumps(values, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
