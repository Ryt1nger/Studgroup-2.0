"""Encrypted, consent-bound personal materialization and owner projection."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from studgroup.ranepa_personal import personal_student_rows

from studgroup_api.adapters.university_account_crypto import Envelope, EnvelopeCipher, WrappedKey
from studgroup_api.application.lk_worker import Access, authorize
from studgroup_api.application.registration import RegistrationService
from studgroup_api.domain.bootstrap import BootstrapFailure, PersonalResult, PersonalTask
from studgroup_api.storage.bootstrap_ydb import current_task, validated
from studgroup_api.storage.database import Database
from studgroup_api.storage.ydb import YdbStore
from studgroup_api.storage.ydb_repository import Row, YdbRepository, timestamp


def pack(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def scope(access: Access, expiry: datetime, cipher: EnvelopeCipher, revision: str) -> bytes:
    return b"academic-v1\x00" + revision.encode() + access.scope(expiry, cipher.environment)


def save_collection(
    repo: YdbRepository,
    cipher: EnvelopeCipher,
    task: PersonalTask,
    result: PersonalResult,
    now: datetime,
) -> None:
    data = result.collection
    if (
        not data
        or data.revision() != result.data_revision
        or not all((data.schedule, data.attendance, data.performance))
    ):
        raise BootstrapFailure("invalid_result", retryable=False)
    access = authorize(repo, task, frozenset({repo.identity_telegram_id(task.user_id)}))
    expiry = now + timedelta(days=1)
    payload = pack([data.schedule, data.attendance, data.performance]).encode()
    envelope = cipher.seal_session(payload, scope(access, expiry, cipher, result.data_revision))
    key = envelope.wrapped_key
    values: Row = dict(
        user_id=str(task.user_id),
        account_revision=task.account_revision,
        selection_revision=task.selection_version,
        storage_event_id=access.storage_id,
        access_event_id=access.access_id,
        data_revision=result.data_revision,
        observed_at=now,
        expires_at=expiry,
        kek_id=key.key_id,
        kek_version=key.key_version,
        wrapped_nonce=key.nonce,
        wrapped_dek=key.ciphertext,
        nonce=envelope.nonce,
        ciphertext=envelope.ciphertext,
    )
    decl, params = repo.parameters("personal_collection", values)
    fields = ", ".join(values)
    args = ", ".join("$" + k for k in values)
    repo.rows(f"{decl} UPSERT INTO personal_collection ({fields}) VALUES ({args});", params)


def merge_schedule(shared: list[Row], own: list[Row]) -> list[Row]:
    """Use common timetable for ordinary lessons; resolve choices from this LK only."""
    def slot(r: Row) -> tuple[str, ...]:
        return tuple(
            " ".join(str(r[k]).casefold().replace("ё", "е").split())
            for k in ("day", "starts", "ends", "subject")
        )

    def choice(row: Row) -> bool:
        return bool(row.get("choice_generic") or row.get("has_alternatives"))

    # Discard unverified private rows before resolving alternatives. The public
    # site never supplies a student's selected subgroup or personal variant.
    private = personal_student_rows([r for r in own if r.get("personal_verified") is True])
    own_by_slot: dict[tuple[str, ...], list[Row]] = {}
    for row in private:
        own_by_slot.setdefault(slot(row), []).append(row)
    common_slots = {slot(row) for row in shared if not choice(row)}
    public_slots = {slot(row) for row in shared}
    resolved: set[tuple[str, ...]] = set()
    consumed = set(public_slots)
    choices_by_time: dict[tuple[str, ...], set[tuple[str, ...]]] = {}
    for row in shared:
        if choice(row):
            key = slot(row)
            choices_by_time.setdefault(key[:3], set()).add(key)
    rows = [dict(row, source="public") for row in shared if not choice(row)]
    for row in shared:
        key = slot(row)
        if not choice(row) or key in common_slots or key in resolved:
            continue
        resolved.add(key)
        candidates = own_by_slot.get(key, [])
        # The public portal may show a generic elective name while the LK
        # names the actual course. Match the time only when a single public
        # choice and one independently verified LK-only lesson are present.
        if not candidates and len(choices_by_time[key[:3]]) == 1:
            unmatched = [r for r in private if slot(r)[:3] == key[:3] and slot(r) not in public_slots]
            distinct = {pack(r): r for r in unmatched}
            if len(distinct) == 1:
                candidates = list(distinct.values())
                consumed.add(slot(candidates[0]))
        verified = {pack(r): r for r in candidates if not r.get("choice_generic")}
        if len(verified) == 1 and not any(r.get("choice_generic") for r in candidates):
            rows.append(dict(next(iter(verified.values())), source="lk"))
        else:
            # Unresolved or conflicting choices must never inherit a public
            # variant's room, teacher, link or subgroup as personal evidence.
            generic = {k: row[k] for k in ("day", "starts", "ends", "subject", "cancelled")}
            if candidates:
                generic.update(teacher=None, room=None, stream_label=None)
            rows.append(dict(generic, source="public", choice_generic=True))
    # Genuine LK-only lessons supplement the common schedule. An ordinary
    # lesson already supplied by the common source is not overwritten by LK.
    rows.extend(dict(r, source="lk") for r in private if slot(r) not in consumed)
    return sorted({pack(r): r for r in rows}.values(), key=slot)


def owner_snapshot(
    service: RegistrationService,
    store: YdbStore,
    db: Database,
    cipher: EnvelopeCipher,
    token: str,
    context: str,
    allowed: frozenset[int],
) -> Row | None:
    def read(repo: YdbRepository) -> tuple[PersonalTask, Access, Row] | None:
        auth = service.require_session(repo, token, context)
        task = current_task(repo, auth.user_id)
        if task is None:
            return None
        access = authorize(repo, task, allowed)
        row = repo.one("personal_collection", str(task.user_id))
        if (
            not row
            or row["storage_event_id"] != access.storage_id
            or row["access_event_id"] != access.access_id
        ):
            return None
        return task, access, row

    snapshot = validated(store, read)
    if not snapshot:
        return None
    task, access, row = snapshot
    expiry = timestamp(row["expires_at"])
    encrypted = Envelope(
        row["nonce"],
        row["ciphertext"],
        WrappedKey(row["kek_id"], row["kek_version"], row["wrapped_nonce"], row["wrapped_dek"]),
    )
    values = json.loads(
        cipher.open_session(encrypted, scope(access, expiry, cipher, row["data_revision"]))
    )
    schedule, attendance, grades = map(json.loads, values)
    with db.transaction() as session:
        public = session.execute(
            text(
                "SELECT payload,observed_at FROM studgroup_product.public_schedule WHERE group_id=:gid ORDER BY observed_at DESC LIMIT 1"
            ),
            {"gid": task.group_id},
        ).first()
    base = json.loads(public[0]) if public else {}
    if validated(store, read) != snapshot:
        return None
    now = datetime.now(UTC)
    return dict(
        schedule=schedule,
        attendance=attendance,
        academic=grades,
        public=base,
        lessons=merge_schedule(base.get("lessons", []), schedule["lessons"]),
        personal_stale=now >= expiry,
        public_stale=not public or now - public[1] >= timedelta(hours=24),
        observed_at=timestamp(row["observed_at"]).isoformat(),
    )
