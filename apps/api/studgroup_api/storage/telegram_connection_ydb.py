"""Connection tables on the existing native serializable YDB runner.

No driver, pool, retry loop, auth controller or shared schema runner is created.
The v4 manifest and shared selection interface must be integrated by Agent 00.
"""
from collections.abc import Callable
from typing import Any, TypeVar
from uuid import UUID

import ydb

from studgroup_api.application.telegram_connection import (
    AUTHORIZATION_PATTERN,
    PersonalTransaction,
    require,
)
from studgroup_api.application.telegram_connection_budget import check_budget, phase_deadline
from studgroup_api.domain.health import DependencyUnavailable
from studgroup_api.domain.telegram_connection import (
    Attempt,
    AttemptPhase,
    ConnectionCode,
    ConnectionError,
    EventReceipt,
    Evidence,
    Installation,
    PendingChange,
    Selection,
    StartReceipt,
)
from studgroup_api.storage.ydb import YdbStore
from studgroup_api.storage.ydb_repository import (
    KeyConflict,
    Row,
    YdbRepository,
    digest,
    telegram_id,
    timestamp,
    uuid_value,
)

T = TypeVar("T")
ATTEMPTS = "telegram_connection_attempts"
TOKENS = "telegram_connection_token_keys"
ACTIVE = "telegram_active_connection_attempts"
MEMBERS = "telegram_group_memberships"
EVENTS = "telegram_connection_events"
STARTS = "telegram_connection_start_events"
PENDING = "telegram_pending_change_events"
MEMBER_EPOCHS = "telegram_member_epochs"

# Only static identifiers from this module are interpolated. Values are bound
# parameters; optional fields are encoded with the SDK's OptionalType.
TYPES = {
    "attempt_id": "Utf8", "user_id": "Utf8", "auth_session_id": "Utf8",
    "group_id": "Utf8", "selection_revision": "Uint64", "token_digest": "String",
    "authorization_revision": "Utf8", "member_epoch": "Uint64",
    "expires_at": "Timestamp", "phase": "Utf8", "candidate_id": "Utf8",
    "candidate_chat_id": "Int64", "candidate_label": "Utf8", "operation_id": "Utf8",
    "observation_epoch": "Uint64", "observed_at": "Timestamp", "binding_revision": "Uint64",
    "checked_at": "Timestamp", "permissions_policy_version": "Utf8",
    "bot_namespace": "Utf8", "update_id": "Uint64", "chat_id": "Int64",
    "bot_changed": "Bool", "applied": "Bool", "installation": "Utf8",
    "departed_telegram_id": "Uint64",
}
KEYS = {
    ATTEMPTS: ("attempt_id",), TOKENS: ("token_digest",), ACTIVE: ("group_id",),
    MEMBERS: ("user_id", "group_id"), EVENTS: ("bot_namespace", "update_id"),
    STARTS: ("bot_namespace", "update_id"), PENDING: ("chat_id", "operation_id"),
    MEMBER_EPOCHS: ("user_id", "group_id"),
}
OPTIONAL = {
    "candidate_id", "candidate_chat_id", "candidate_label", "operation_id",
    "observation_epoch", "observed_at", "installation", "departed_telegram_id",
}


def number(value: object, *, signed: bool = False) -> int:
    if type(value) is not int:
        raise ConnectionError(ConnectionCode.DEPENDENCY)
    if signed:
        require(-(1 << 52) < value < 0, ConnectionCode.DEPENDENCY)
    else:
        require(0 <= value < (1 << 64), ConnectionCode.DEPENDENCY)
    return value


def boolean(value: object) -> bool:
    if type(value) is not bool:
        raise ConnectionError(ConnectionCode.DEPENDENCY)
    return value


def string(value: object) -> str:
    if not isinstance(value, str):
        raise ConnectionError(ConnectionCode.DEPENDENCY)
    return value


def optional_uuid(value: object) -> UUID | None:
    return None if value is None else uuid_value(value)


def uuid_text(value: UUID | None) -> str | None:
    return None if value is None else str(value)


class YdbTelegramTransaction:
    def __init__(
        self, repo: YdbRepository, resolve_selection: Callable[[YdbRepository, UUID], Selection],
        resolve_original: Callable[[YdbRepository, UUID], Selection],
    ) -> None:
        self.repo = repo
        self.resolve_selection = resolve_selection
        self.resolve_original = resolve_original

    def selection(self, session_id: UUID) -> Selection:
        return self.resolve_selection(self.repo, session_id)

    def original_selection(self, session_id: UUID) -> Selection:
        return self.resolve_original(self.repo, session_id)

    def _params(self, values: Row) -> tuple[str, dict[str, tuple[Any, Any]]]:
        declarations = []
        params: dict[str, tuple[Any, Any]] = {}
        for name, value in values.items():
            kind = TYPES[name]
            optional = value is None
            require(not optional or name in OPTIONAL, ConnectionCode.DEPENDENCY)
            primitive = getattr(ydb.PrimitiveType, kind)
            param_type = ydb.OptionalType(primitive) if optional else primitive
            declarations.append(f"DECLARE ${name} AS {kind}{'?' if optional else ''};")
            params[f"${name}"] = (value, param_type)
        return "\n".join(declarations), params

    def _select(self, table: str, where: Row, limit: int = 2) -> list[Row]:
        require(table in KEYS and bool(where) and set(where) <= set(KEYS[table]),
                ConnectionCode.DEPENDENCY)
        decl, params = self._params(where)
        predicate = " AND ".join(f"{key} = ${key}" for key in where)
        return self.repo.rows(f"{decl}\nSELECT * FROM {table} WHERE {predicate} LIMIT {limit};", params)

    def _one(self, table: str, key: Row) -> Row | None:
        require(set(key) == set(KEYS[table]), ConnectionCode.DEPENDENCY)
        rows = self._select(table, key)
        require(len(rows) <= 1, ConnectionCode.DEPENDENCY)
        return rows[0] if rows else None

    def _insert(self, table: str, values: Row) -> None:
        key = {k: values[k] for k in KEYS[table]}
        if self._one(table, key) is not None:
            raise KeyConflict()
        decl, params = self._params(values)
        names = ", ".join(values)
        bound = ", ".join(f"${name}" for name in values)
        self.repo.rows(f"{decl}\nINSERT INTO {table} ({names}) VALUES ({bound});", params)

    def _update(self, table: str, values: Row) -> None:
        key = {k: values[k] for k in KEYS[table]}
        require(self._one(table, key) is not None, ConnectionCode.DEPENDENCY)
        decl, params = self._params(values)
        changes = ", ".join(f"{k} = ${k}" for k in values if k not in key)
        predicate = " AND ".join(f"{k} = ${k}" for k in key)
        self.repo.rows(f"{decl}\nUPDATE {table} SET {changes} WHERE {predicate};", params)

    def _delete(self, table: str, key: Row) -> None:
        require(set(key) == set(KEYS[table]), ConnectionCode.DEPENDENCY)
        decl, params = self._params(key)
        predicate = " AND ".join(f"{k} = ${k}" for k in key)
        self.repo.rows(f"{decl}\nDELETE FROM {table} WHERE {predicate};", params)

    def _attempt_id(self, attempt_id: UUID) -> Attempt:
        row = self._one(ATTEMPTS, {"attempt_id": str(attempt_id)})
        if row is None:
            raise ConnectionError(ConnectionCode.DEPENDENCY)
        try:
            a = Attempt(
                id=uuid_value(row["attempt_id"]), user_id=uuid_value(row["user_id"]),
                session_id=uuid_value(row["auth_session_id"]), group_id=uuid_value(row["group_id"]),
                selection_revision=number(row["selection_revision"]),
                authorization_revision=string(row["authorization_revision"]),
                namespace=string(row["bot_namespace"]), digest=digest(row["token_digest"]),
                expires_at=timestamp(row["expires_at"]), phase=AttemptPhase(row["phase"]),
                candidate_id=optional_uuid(row["candidate_id"]),
                chat_id=None if row["candidate_chat_id"] is None else number(
                    row["candidate_chat_id"], signed=True,
                ),
                label=None if row["candidate_label"] is None else string(row["candidate_label"]),
                operation_id=optional_uuid(row["operation_id"]),
                epoch=None if row["observation_epoch"] is None else number(row["observation_epoch"]),
                observed_at=None if row["observed_at"] is None else timestamp(row["observed_at"]),
            )
        except (ValueError, KeyError, TypeError):
            raise ConnectionError(ConnectionCode.DEPENDENCY) from None
        require(a.id == attempt_id and a.selection_revision > 0 and bool(a.namespace)
                and bool(AUTHORIZATION_PATTERN.fullmatch(a.authorization_revision)),
                ConnectionCode.DEPENDENCY)
        require((a.candidate_id is None) == (a.chat_id is None), ConnectionCode.DEPENDENCY)
        if a.phase in {AttemptPhase.CANDIDATE, AttemptPhase.PENDING, AttemptPhase.DONE}:
            require(a.candidate_id is not None and a.chat_id is not None, ConnectionCode.DEPENDENCY)
        if a.phase in {AttemptPhase.PENDING, AttemptPhase.DONE}:
            require(a.operation_id is not None and a.epoch is not None and a.observed_at is not None,
                    ConnectionCode.DEPENDENCY)
        return a

    def attempt(self, group_id: UUID) -> Attempt | None:
        row = self._one(ACTIVE, {"group_id": str(group_id)})
        if row is None:
            return None
        a = self._attempt_id(uuid_value(row["attempt_id"]))
        require(a.group_id == group_id, ConnectionCode.DEPENDENCY)
        return a

    def by_digest(self, value: bytes) -> Attempt | None:
        row = self._one(TOKENS, {"token_digest": digest(value)})
        if row is None:
            return None
        a = self._attempt_id(uuid_value(row["attempt_id"]))
        require(a.digest == value, ConnectionCode.DEPENDENCY)
        return a

    def put_attempt(self, attempt: Attempt) -> None:
        values = {
            "attempt_id": str(attempt.id), "user_id": str(attempt.user_id),
            "auth_session_id": str(attempt.session_id), "group_id": str(attempt.group_id),
            "selection_revision": attempt.selection_revision, "bot_namespace": attempt.namespace,
            "authorization_revision": attempt.authorization_revision,
            "token_digest": attempt.digest,
            "expires_at": attempt.expires_at, "phase": attempt.phase.value,
            "candidate_id": uuid_text(attempt.candidate_id), "candidate_chat_id": attempt.chat_id,
            "candidate_label": attempt.label, "operation_id": uuid_text(attempt.operation_id),
            "observation_epoch": attempt.epoch, "observed_at": attempt.observed_at,
        }
        old = self._one(ATTEMPTS, {"attempt_id": str(attempt.id)})
        current = self.attempt(attempt.group_id)
        if old is None:
            require(attempt.phase == AttemptPhase.ISSUED, ConnectionCode.DEPENDENCY)
            require(current is None or current.phase in {AttemptPhase.CANCELLED, AttemptPhase.FAILED},
                    ConnectionCode.PENDING)
            self._insert(ATTEMPTS, values)
            self._insert(TOKENS, {"token_digest": attempt.digest, "attempt_id": str(attempt.id)})
            guard = {"group_id": str(attempt.group_id), "attempt_id": str(attempt.id)}
            if current is None:
                self._insert(ACTIVE, guard)
            else:
                self._update(ACTIVE, guard)
            return
        previous = self._attempt_id(attempt.id)
        require(current == previous and previous.user_id == attempt.user_id
                and previous.session_id == attempt.session_id and previous.group_id == attempt.group_id
                and previous.selection_revision == attempt.selection_revision
                and previous.authorization_revision == attempt.authorization_revision
                and previous.namespace == attempt.namespace and previous.digest == attempt.digest
                and previous.expires_at == attempt.expires_at,
                ConnectionCode.DEPENDENCY)
        allowed = {
            AttemptPhase.ISSUED: {AttemptPhase.CANDIDATE, AttemptPhase.CANCELLED},
            AttemptPhase.CANDIDATE: {AttemptPhase.PENDING, AttemptPhase.CANCELLED},
            AttemptPhase.PENDING: {AttemptPhase.DONE, AttemptPhase.FAILED},
        }
        if previous == attempt:
            return
        require(attempt.phase in allowed.get(previous.phase, set()), ConnectionCode.DEPENDENCY)
        self._update(ATTEMPTS, values)

    def evidence(self, user_id: UUID, group_id: UUID) -> Evidence | None:
        row = self._one(MEMBERS, {"user_id": str(user_id), "group_id": str(group_id)})
        if row is None:
            return None
        e = Evidence(
            uuid_value(row["user_id"]), uuid_value(row["group_id"]),
            number(row["selection_revision"]), number(row["binding_revision"]),
            number(row["observation_epoch"]), string(row["authorization_revision"]),
            timestamp(row["checked_at"]),
            timestamp(row["expires_at"]), string(row["permissions_policy_version"]),
            number(row["member_epoch"]),
        )
        require(e.user_id == user_id and e.group_id == group_id and e.checked_at < e.expires_at
                and e.permissions_policy_version == "telegram-registration-v1"
                and bool(AUTHORIZATION_PATTERN.fullmatch(e.authorization_revision)),
                ConnectionCode.DEPENDENCY)
        return e

    def put_evidence(self, evidence: Evidence) -> None:
        values = {
            "user_id": str(evidence.user_id), "group_id": str(evidence.group_id),
            "selection_revision": evidence.selection_revision,
            "authorization_revision": evidence.authorization_revision,
            "binding_revision": evidence.binding_revision, "observation_epoch": evidence.epoch,
            "checked_at": evidence.checked_at, "expires_at": evidence.expires_at,
            "permissions_policy_version": evidence.permissions_policy_version,
            "member_epoch": evidence.member_epoch,
        }
        previous = self.evidence(evidence.user_id, evidence.group_id)
        if previous is None:
            self._insert(MEMBERS, values)
        elif (previous.member_epoch, previous.epoch, previous.checked_at) <= (
            evidence.member_epoch, evidence.epoch, evidence.checked_at,
        ):
            self._update(MEMBERS, values)

    def member_epoch(self, user_id: UUID, group_id: UUID) -> int:
        row = self._one(MEMBER_EPOCHS, {"user_id": str(user_id), "group_id": str(group_id)})
        return 0 if row is None else number(row["member_epoch"])

    def invalidate_member(self, user_id: UUID, group_id: UUID) -> None:
        key = {"user_id": str(user_id), "group_id": str(group_id)}
        row = self._one(MEMBER_EPOCHS, key)
        if row is None:
            self._insert(MEMBER_EPOCHS, {**key, "member_epoch": 1})
        else:
            self._update(MEMBER_EPOCHS, {**key, "member_epoch": number(row["member_epoch"]) + 1})

    def resolve_member(self, telegram_user_id: int, group_id: UUID) -> UUID | None:
        account = self.repo.one("telegram_accounts", telegram_user_id)
        if account is None:
            return None
        user_id = uuid_value(account["user_id"])
        user, _ = self.repo.identity(user_id)
        require(telegram_id(user["telegram_user_id"]) == telegram_user_id, ConnectionCode.DEPENDENCY)
        selection = self.repo.get_group_selection(user_id)
        return user_id if selection is not None and selection.group.id == group_id else None

    def _event_key(self, namespace: str, update_id: int) -> Row:
        return {"bot_namespace": namespace, "update_id": number(update_id)}

    def event(self, namespace: str, update_id: int) -> EventReceipt | None:
        row = self._one(EVENTS, self._event_key(namespace, update_id))
        if row is None:
            return None
        return EventReceipt(
            uuid_value(row["operation_id"]), number(row["chat_id"], signed=True),
            boolean(row["bot_changed"]), boolean(row["applied"]),
            None if row["departed_telegram_id"] is None else telegram_id(row["departed_telegram_id"]),
        )

    def put_event(self, namespace: str, update_id: int, receipt: EventReceipt) -> None:
        previous = self.event(namespace, update_id)
        values = {
            **self._event_key(namespace, update_id), "operation_id": str(receipt.operation_id),
            "chat_id": receipt.chat_id, "bot_changed": receipt.bot_changed, "applied": receipt.applied,
            "departed_telegram_id": receipt.departed_telegram_id,
        }
        if previous is None:
            self._insert(EVENTS, values)
        else:
            require(previous.operation_id == receipt.operation_id
                    and previous.chat_id == receipt.chat_id
                    and previous.bot_changed == receipt.bot_changed
                    and previous.departed_telegram_id == receipt.departed_telegram_id
                    and (not previous.applied or receipt.applied), ConnectionCode.DEPENDENCY)
            if previous != receipt:
                self._update(EVENTS, values)

    def start_receipt(self, namespace: str, update_id: int) -> StartReceipt | None:
        row = self._one(STARTS, self._event_key(namespace, update_id))
        if row is None:
            return None
        return StartReceipt(uuid_value(row["attempt_id"]), number(row["chat_id"], signed=True))

    def put_start_receipt(self, namespace: str, update_id: int, receipt: StartReceipt) -> None:
        previous = self.start_receipt(namespace, update_id)
        if previous is not None:
            require(previous == receipt, ConnectionCode.DEPENDENCY)
            return
        self._insert(STARTS, {
            **self._event_key(namespace, update_id), "attempt_id": str(receipt.attempt_id),
            "chat_id": receipt.chat_id,
        })

    def _change(self, row: Row) -> PendingChange:
        try:
            return PendingChange(
                number(row["chat_id"], signed=True), uuid_value(row["operation_id"]),
                None if row["installation"] is None else Installation(row["installation"]),
            )
        except ValueError:
            raise ConnectionError(ConnectionCode.DEPENDENCY) from None

    def pending_changes(self, chat_id: int) -> list[PendingChange]:
        return [self._change(row) for row in self._select(PENDING, {"chat_id": chat_id}, 17)]

    def put_pending_change(self, change: PendingChange) -> None:
        key = {"chat_id": change.chat_id, "operation_id": str(change.operation_id)}
        previous = self._one(PENDING, key)
        if previous is not None:
            require(self._change(previous) == change, ConnectionCode.DEPENDENCY)
            return
        self._insert(PENDING, {
            **key, "installation": change.installation.value if change.installation else None,
        })

    def clear_pending_change(self, change: PendingChange) -> None:
        key = {"chat_id": change.chat_id, "operation_id": str(change.operation_id)}
        previous = self._one(PENDING, key)
        if previous is not None:
            require(self._change(previous) == change, ConnectionCode.DEPENDENCY)
            self._delete(PENDING, key)


def validated_native(store: YdbStore, callback: Callable[[YdbRepository], T]) -> T:
    def validated(repo: YdbRepository) -> T:
        store.check_version(repo)
        # Fail closed until the common manifest recognizes the reserved v4.
        rows = repo.rows("SELECT version FROM schema_migrations WHERE version = 4;")
        require(len(rows) == 1 and rows[0]["version"] == 4, ConnectionCode.DEPENDENCY)
        return callback(repo)
    try:
        result = store.run_native(validated, deadline=phase_deadline())
        check_budget()
        return result
    except DependencyUnavailable:
        raise ConnectionError(ConnectionCode.DEPENDENCY) from None


class YdbTelegramPersonalStore:
    def __init__(
        self, store: YdbStore, resolve_selection: Callable[[YdbRepository, UUID], Selection],
        resolve_original: Callable[[YdbRepository, UUID], Selection],
    ) -> None:
        self.store = store
        self.resolve_selection = resolve_selection
        self.resolve_original = resolve_original

    def run(self, fn: Callable[[PersonalTransaction], T]) -> T:
        return validated_native(
            self.store,
            lambda repo: fn(YdbTelegramTransaction(repo, self.resolve_selection, self.resolve_original)),
        )
