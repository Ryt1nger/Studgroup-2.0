"""Personal queue using the existing native serializable YDB runner."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TypeVar
from uuid import UUID, uuid4

from studgroup_api.adapters.admin_diagnostics import Code, personal_run
from studgroup_api.adapters.university_account_crypto import EnvelopeCipher
from studgroup_api.domain.academic_group import normalize_group_code
from studgroup_api.domain.bootstrap import (
    LEASE_SECONDS,
    MAX_ATTEMPTS,
    PRIORITY,
    SESSION_FAILURES,
    JobStage,
    JobStatus,
    JobView,
    PersonalLease,
    PersonalResult,
    PersonalTask,
    personal_retry,
    retry_delay,
    validate_personal,
)
from studgroup_api.domain.registration import RegistrationError
from studgroup_api.domain.university_account import AccountState, ConsentStatus, view
from studgroup_api.storage.ydb import YdbStore
from studgroup_api.storage.ydb_repository import Row, YdbRepository, broken, timestamp, uuid_value

T = TypeVar("T")
TABLE = "personal_bootstrap_jobs"


def validated(store: YdbStore, callback: Callable[[YdbRepository], T]) -> T:
    def execute(repo: YdbRepository) -> T:
        store.check_version(repo)
        if isinstance(repo, YdbRepository):
            repo.reuse_snapshot_reads()
        return callback(repo)

    return store.run_native(execute)


def pilot_public_groups(store: YdbStore, allowed: frozenset[int]) -> frozenset[UUID]:
    """Limit real network collectors to groups selected by closed-pilot accounts.

    This is deliberately independent of LK consent: the public task begins
    immediately after the group's official code is saved at step two.
    """
    def read(repo: YdbRepository) -> frozenset[UUID]:
        result: set[UUID] = set()
        for tid in sorted(allowed):
            identity = repo.one("telegram_accounts", tid)
            if identity is not None:
                selected = repo.get_group_selection(uuid_value(identity["user_id"]))
                if selected is not None:
                    result.add(selected.group.id)
        return frozenset(result)
    return validated(store, read)


def replace_job(repo: YdbRepository, task: PersonalTask | None, user_id: UUID, now: datetime) -> None:
    """Atomic enqueue or cancellation in the caller's LK save/delete transaction."""
    previous = repo.one(TABLE, str(user_id))
    if task is not None and task.user_id != user_id:
        raise broken()
    if previous is not None:
        if task is not None and task_from(previous) == task:
            return
        if repo.lk_worker and not previous["verification_revision"] and previous["status"] in {"running", "queued", "retry_wait"}:
            repo.notices.append((Code.LK_CANCELLED, personal_run(
                user_id, previous["account_revision"], previous["selection_version"])))
        decl, params = repo.parameters(TABLE, {"user_id": str(user_id)})
        repo.rows(f"{decl} DELETE FROM {TABLE} WHERE user_id=$user_id;", params)
    if task is not None:
        if repo.lk_worker:
            repo.notices.append((Code.LK_QUEUED, personal_run(user_id, task.account_revision, task.selection_version)))
        repo.insert(TABLE, {
            "user_id": str(user_id), "group_id": str(task.group_id),
            "institution_id": task.institution_id, "selection_version": task.selection_version,
            "account_revision": task.account_revision, "status": JobStatus.QUEUED.value,
            "stage": JobStage.WAITING.value, "attempts": 0, "priority": PRIORITY,
            "available_at": now, "lease_until": now, "lease_token": "", "error_code": "",
            "data_revision": "", "verification_revision": "", "enrollment_revision": "",
            "updated_at": now,
        })


def task_from(row: Row) -> PersonalTask:
    if (
        row["institution_id"] != "ranepa"
        or type(row["selection_version"]) is not int or not 1 <= row["selection_version"] <= (1 << 53) - 1
        or type(row["account_revision"]) is not int or row["account_revision"] <= 0
    ):
        raise broken()
    return PersonalTask(
        uuid_value(row["user_id"]), uuid_value(row["group_id"]), row["institution_id"],
        row["selection_version"], row["account_revision"],
    )


def job_view(row: Row | None) -> JobView:
    if row is None:
        return JobView()
    if type(row["attempts"]) is not int or not 0 <= row["attempts"] <= MAX_ATTEMPTS:
        raise broken()
    return JobView(JobStatus(row["status"]), JobStage(row["stage"]), row["attempts"], row["error_code"] or None)


def current_task(repo: YdbRepository, user_id: UUID) -> PersonalTask | None:
    selection = repo.get_group_selection(user_id)
    if selection is None:
        return None
    account = repo.university_account_state(user_id, selection.group.institution_id)
    status = view(account)
    if (
        not account.saved or status.storage_consent_status != ConsentStatus.ACCEPTED
        or status.access_consent_status != ConsentStatus.ACCEPTED
    ):
        return None
    return PersonalTask(
        user_id, selection.group.id, selection.group.institution_id,
        selection.version, account.revision,
    )


def update_job(repo: YdbRepository, user_id: UUID, **values: object) -> None:
    allowed = {
        "status", "stage", "attempts", "available_at", "lease_until", "lease_token",
        "error_code", "data_revision", "verification_revision", "enrollment_revision", "updated_at",
    }
    if not values or not values.keys() <= allowed:
        raise broken()
    decl, params = repo.parameters(TABLE, {"user_id": str(user_id), **values})
    assignments = ", ".join(f"{key}=${key}" for key in values)
    repo.rows(f"{decl} UPDATE {TABLE} SET {assignments} WHERE user_id=$user_id;", params)


def ensure_personal(repo: YdbRepository, user_id: UUID, now: datetime) -> None:
    """Idempotent recovery for users upgraded from v4, on authenticated preparation."""
    task = current_task(repo, user_id)
    if task is not None:
        replace_job(repo, task, user_id, now)


def refresh_authorization(repo: YdbRepository, uid: UUID, now: datetime) -> None:
    """Only on a fresh signed Mini App launch, never on a poll or proof replay."""
    row = repo.one(TABLE, str(uid))
    if not row or not row["verification_revision"]:
        return
    if row["status"] == "succeeded" and repo.lk_worker:
        saved = repo.one("personal_collection", str(uid))
        if not saved or timestamp(saved["expires_at"]) > now:
            return
    elif row["status"] != "queued" or row["data_revision"] or row["enrollment_revision"]:
        return
    task = task_from(row)
    if current_task(repo, uid) != task:
        return
    update_job(repo, uid, status="queued", stage="waiting", data_revision="", enrollment_revision="", verification_revision="", attempts=0, available_at=now, updated_at=now)
    decl, params = repo.parameters("university_account_state", {"user_id": str(uid)})
    repo.rows(f"{decl} UPDATE university_account_state SET verified_revision=NULL WHERE user_id=$user_id;", params)
    repo.notices.append((Code.LK_QUEUED, personal_run(uid, task.account_revision, task.selection_version)))


def real_enrollment_row(
    task: PersonalTask, result: PersonalResult, account: AccountState,
    selected_code: str, now: datetime,
) -> Row | None:
    """Bind authoritative source evidence to current real consents and selection."""
    proof = result.real_enrollment
    storage, access = account.storage.acceptance, account.access.acceptance
    consent = view(account)
    if (
        proof is None or storage is None or access is None
        or storage.synthetic or access.synthetic or not account.saved
        or consent.storage_consent_status != ConsentStatus.ACCEPTED
        or consent.access_consent_status != ConsentStatus.ACCEPTED
        or proof.selection_version != task.selection_version
        or proof.user_id != task.user_id or proof.account_revision != task.account_revision
        or account.revision != task.account_revision
        or storage.user_id != task.user_id or access.user_id != task.user_id
        or storage.institution_id != task.institution_id or access.institution_id != task.institution_id
        or proof.storage_event_id != storage.event_id or proof.access_event_id != access.event_id
        or storage.event_id == access.event_id
        or proof.observed_at.tzinfo is None
        or not max(storage.recorded_at, access.recorded_at, now - timedelta(minutes=5))
        <= proof.observed_at <= now
    ):
        return None
    try:
        if normalize_group_code(proof.observed_group_code) != normalize_group_code(selected_code):
            return None
    except RegistrationError:
        return None
    return {
        "user_id": str(task.user_id), "group_id": str(task.group_id),
        "selection_revision": task.selection_version, "account_revision": task.account_revision,
        "verification_revision": result.verification_revision, "enrollment_revision": result.enrollment_revision,
        "storage_event_id": str(storage.event_id), "access_event_id": str(access.event_id),
        "valid_until": proof.observed_at + timedelta(hours=24),
    }


class PersonalQueue:
    def __init__(self, store: YdbStore, *, collection_ids: frozenset[int] | None = None,
                 cipher: EnvelopeCipher | None = None) -> None:
        self.collection_ids = collection_ids
        self.cipher = cipher
        self.store = store

    def claim(self, now: datetime | None = None, *, login_ids: frozenset[int] | None = None) -> PersonalLease | None:
        instant = now or datetime.now(UTC)

        def claim(repo: YdbRepository) -> PersonalLease | None:
            decl, params = repo.parameters(TABLE, {"available_at": instant})
            # A bounded candidate scan. Serializable selection + write fences
            # competing workers. No external operation inside this callback.
            scope = ""
            pilot = login_ids if login_ids is not None else self.collection_ids
            if repo.lk_worker and pilot is None:
                return None
            if pilot is not None:
                if repo.consent_version is not None or not repo.lk_worker or not pilot:
                    return None
                # Resolve only the closed allowlist, never take another user's lease.
                keys = []
                for i, tid in enumerate(sorted(pilot)):
                    account = repo.one("telegram_accounts", tid)
                    if account is not None:
                        key = f"$pilot{i}"
                        decl += f"\nDECLARE {key} AS Utf8;"
                        params[key] = repo.parameters(TABLE, {"user_id": account["user_id"]})[1]["$user_id"]
                        keys.append(key)
                if not keys:
                    return None
                scope = ("AND verification_revision='' AND data_revision='' AND enrollment_revision='' "
                         "AND user_id IN (" + ", ".join(keys) + ")")
                if self.collection_ids is not None:
                    scope = scope.replace("verification_revision=''", "verification_revision<>''")
            rows = repo.rows(f"""{decl}
                SELECT * FROM {TABLE}
                WHERE ((status IN ('queued','retry_wait') AND available_at<=$available_at)
                   OR (status='running' AND lease_until<=$available_at)) {scope}
                ORDER BY priority DESC, available_at, user_id LIMIT 8;
            """, params)
            for row in rows:
                task = task_from(row)
                status = job_view(row)
                if current_task(repo, task.user_id) != task:
                    update_job(repo, task.user_id, status="failed", stage="done",
                               error_code="authorization_changed", lease_token="", updated_at=instant)
                    continue
                if status.attempts >= MAX_ATTEMPTS:
                    update_job(repo, task.user_id, status="failed", stage="done",
                               error_code="lease_expired", lease_token="", updated_at=instant)
                    continue
                token = uuid4()
                attempts = status.attempts + 1
                update_job(repo, task.user_id, status="running", stage="collecting", attempts=attempts,
                           lease_until=instant + timedelta(seconds=LEASE_SECONDS), lease_token=str(token),
                           error_code="", updated_at=instant)
                return PersonalLease(task, token, attempts)
            return None

        return validated(self.store, claim)

    @staticmethod
    def _owns(repo: YdbRepository, lease: PersonalLease, now: datetime) -> bool:
        row = repo.one(TABLE, str(lease.task.user_id))
        if (row is None or row["status"] != "running" or row["lease_token"] != str(lease.token)
                or row["attempts"] != lease.attempts or timestamp(row["lease_until"]) <= now):
            return False
        current = task_from(row)
        if current == lease.task:
            return True
        if repo.lk_worker:
            return False
        # A group correction preserves the existing personal scan, but cannot
        # carry an old enrollment result into the new group.
        return (repo.consent_version is None and current.user_id == lease.task.user_id
                and current.institution_id == lease.task.institution_id
                and current.account_revision == lease.task.account_revision
                and current.selection_version > lease.task.selection_version
                and current_task(repo, current.user_id) == current)

    def renew(self, lease: PersonalLease, waiting: bool = False) -> bool:
        def renew(repo: YdbRepository) -> bool:
            now = datetime.now(UTC)
            if not self._owns(repo, lease, now) or current_task(repo, lease.task.user_id) != lease.task:
                return False
            row = repo.one(TABLE, str(lease.task.user_id))
            if row is None or row["stage"] == "persisting":
                return False
            update_job(repo, lease.task.user_id, lease_until=now + timedelta(seconds=LEASE_SECONDS),
                       stage="waiting" if waiting else "collecting", updated_at=now)
            return True

        return validated(self.store, renew)

    def persisting(self, lease: PersonalLease, now: datetime | None = None) -> bool:
        instant = now or datetime.now(UTC)

        def mark(repo: YdbRepository) -> bool:
            if not self._owns(repo, lease, instant):
                return False
            if repo.consent_version is not None and current_task(repo, lease.task.user_id) != lease.task:
                return False
            if repo.consent_version is None:
                row = repo.one(TABLE, str(lease.task.user_id))
                if not row or current_task(repo, lease.task.user_id) != task_from(row):
                    return False
            update_job(repo, lease.task.user_id, stage="persisting", updated_at=instant)
            return True

        return validated(self.store, mark)

    def succeed(self, lease: PersonalLease, result: PersonalResult, now: datetime | None = None) -> bool:
        validate_personal(lease.task, result)
        instant = now or datetime.now(UTC)

        def finish(repo: YdbRepository) -> bool:
            task = lease.task
            if not self._owns(repo, lease, instant):
                return False
            current = current_task(repo, task.user_id)
            if current != task and repo.consent_version is None and current is not None and self.collection_ids is None:
                row = repo.one(TABLE, str(task.user_id))
                if row and task_from(row) == current:
                    # Data is personal. Enrollment must be proven independently
                    # for the current group, including on a change back to A.
                    update_job(repo, task.user_id, status="succeeded", stage="done",
                               data_revision=result.data_revision, verification_revision=result.verification_revision,
                               enrollment_revision="", error_code="", lease_token="", updated_at=instant)
                    return True
            if current != task:
                update_job(repo, task.user_id, status="failed", stage="done",
                           error_code="authorization_changed", lease_token="", updated_at=instant)
                return False
            if repo.consent_version is None:
                selection = repo.get_group_selection(task.user_id)
                account = repo.university_account_state(task.user_id, task.institution_id)
                proof = real_enrollment_row(task, result, account, selection.group.group_code, instant) if selection else None
                if proof is None:
                    # A synthetic receipt or an unverified login cannot establish real enrollment.
                    update_job(repo, task.user_id, status="failed", stage="done",
                               error_code="invalid_result", lease_token="", updated_at=instant)
                    return False
                if self.collection_ids is not None:
                    from studgroup_api.application.academic_data import save_collection
                    if self.cipher is None or repo.identity_telegram_id(task.user_id) not in self.collection_ids:
                        raise broken()
                    save_collection(repo, self.cipher, task, result, instant)
                decl, params = repo.parameters("client_enrollment", {"user_id": str(task.user_id)})
                repo.rows(f"{decl} DELETE FROM client_enrollment WHERE user_id=$user_id;", params)
                repo.insert("client_enrollment", proof)
            else:
                # Publish receipt and trusted test verification in ONE transaction.
                # Do not infer installer rights from first registration or collection.
                # Preserve no independent entitlement across a new proof generation.
                key = {"user_id": str(task.user_id), "group_id": str(task.group_id)}
                decl, params = repo.parameters("telegram_synthetic_prerequisites", key)
                repo.rows(f"{decl} DELETE FROM telegram_synthetic_prerequisites WHERE user_id=$user_id AND group_id=$group_id;", params)
                repo.insert("telegram_synthetic_prerequisites", {
                    **key, "account_revision": task.account_revision,
                    "selection_revision": task.selection_version,
                    "verification_revision": result.verification_revision,
                    "enrollment_revision": result.enrollment_revision,
                    "installer_entitled": False,
                })
            decl, params = repo.parameters("university_account_state", {
                "user_id": str(task.user_id), "verified_revision": task.account_revision,
            })
            repo.rows(f"{decl} UPDATE university_account_state SET verified_revision=$verified_revision WHERE user_id=$user_id;", params)
            update_job(repo, task.user_id, status="succeeded", stage="done",
                       data_revision=result.data_revision, verification_revision=result.verification_revision,
                       enrollment_revision=result.enrollment_revision, error_code="", lease_token="", updated_at=instant)
            return True

        return validated(self.store, finish)

    def fail(self, lease: PersonalLease, code: str, retryable: bool, now: datetime | None = None) -> bool:
        instant = now or datetime.now(UTC)

        def finish(repo: YdbRepository) -> bool:
            if not self._owns(repo, lease, instant):
                return False
            retry = personal_retry(code, retryable, lease.attempts)
            if self.collection_ids is not None and code in SESSION_FAILURES and retry:
                repo._lk_delete("lk_browser_sessions", lease.task.user_id)
                update_job(repo, lease.task.user_id, verification_revision="")
            if repo.lk_worker and not retry:
                repo._lk_delete("lk_browser_sessions", lease.task.user_id)
            update_job(repo, lease.task.user_id, status="retry_wait" if retry else "failed",
                       stage="waiting" if retry else "done", error_code=code, lease_token="",
                       available_at=instant + timedelta(seconds=retry_delay(lease.attempts)) if retry else instant,
                       updated_at=instant)
            return True

        return validated(self.store, finish)
