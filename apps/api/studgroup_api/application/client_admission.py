"""Read-only contract for future authoritative academic receipts. No public writer."""
import re
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID


def valid_enrollment(
    row: dict[str, Any] | None, job: dict[str, Any] | None, account: Any,
    user_id: UUID, group_id: UUID, version: int, now: datetime,
) -> bool:
    if not row or not job or not account.saved or account.verified_revision != account.revision:
        return False
    if (row["user_id"] != str(user_id) or row["group_id"] != str(group_id)
            or row["selection_revision"] != version or row["account_revision"] != account.revision
            or not isinstance(row["valid_until"], datetime) or row["valid_until"].tzinfo is None
            or row["valid_until"] <= now):
        return False
    for name in ("verification_revision", "enrollment_revision"):
        if not row[name] or row[name] != job[name]:
            return False
    for slot, name in ((account.storage, "storage_event_id"), (account.access, "access_event_id")):
        event = slot.acceptance
        if not event or event.synthetic is not False or row[name] != str(event.event_id):
            return False
    return bool(row["storage_event_id"] != row["access_event_id"])


def valid_collection(
    row: dict[str, Any] | None, job: dict[str, Any] | None, proof: dict[str, Any] | None,
    account_revision: int, selection_revision: int, now: datetime,
) -> bool:
    """A login or enrollment receipt alone does not establish materialized data."""
    if not row or not job or not proof or job.get("status") != "succeeded":
        return False
    expiry = row.get("expires_at")
    revision = job.get("data_revision")
    return bool(
        isinstance(expiry, datetime) and expiry.tzinfo is not None and expiry > now
        and isinstance(revision, str) and re.fullmatch(r"[0-9a-f]{64}", revision)
        and row.get("account_revision") == account_revision
        and row.get("selection_revision") == selection_revision
        and row.get("data_revision") == revision
        and row.get("storage_event_id") == proof.get("storage_event_id")
        and row.get("access_event_id") == proof.get("access_event_id")
    )


def fresh_chat(
    row: dict[str, Any] | None, namespace: str, user_id: UUID, group_id: UUID,
    revision: int, account_revision: int, chat_id: int, now: datetime,
) -> bool:
    if not row or not namespace:
        return False
    checked = row["checked_at"]
    return bool(
        row["user_id"] == str(user_id) and row["group_id"] == str(group_id)
        and row["bot_namespace"] == namespace and row["confirmed"] is True
        and row["selection_revision"] == revision and row["account_revision"] == account_revision
        and row["chat_id"] == chat_id and isinstance(checked, datetime) and checked.tzinfo is not None
        and checked <= now < checked + timedelta(minutes=5)
    )
