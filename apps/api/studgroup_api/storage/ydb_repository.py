"""All registration rows are accessed in a single native YDB transaction."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import ydb

from studgroup_api.domain.academic_group import normalize_group_code, valid_institution_id
from studgroup_api.domain.registration import (
    MAX_TELEGRAM_ID,
    TEST_CONSENT_VERSION,
    AcademicGroup,
    AcademicGroupSelection,
    AuthSession,
    RegistrationCode,
    RegistrationError,
    RegistrationState,
    RegistrationStep,
    normalize_display_name,
)
from studgroup_api.storage.ydb_schema import TABLES

Row = dict[str, Any]


class KeyConflict(Exception):
    """Confirmed read-before-insert collision; retry the entire transaction."""


def broken() -> RuntimeError:
    return RuntimeError("YDB registration invariant violated")


def uuid_value(value: object) -> UUID:
    if not isinstance(value, str):
        raise broken()
    try:
        result = UUID(value)
    except ValueError:
        raise broken() from None
    if str(result) != value:
        raise broken()
    return result


def timestamp(value: object) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    if type(value) is int:
        try:
            return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=value)
        except OverflowError:
            raise broken() from None
    raise broken()


def digest(value: object) -> bytes:
    if not isinstance(value, bytes) or len(value) != 32:
        raise broken()
    return value


def telegram_id(value: object) -> int:
    if type(value) is not int or not 1 <= value <= MAX_TELEGRAM_ID:
        raise broken()
    return value


class YdbRepository:
    def __init__(self, tx: Any, request_settings: Callable[[], Any]) -> None:
        self.tx = tx
        self.request_settings = request_settings

    def rows(self, statement: str, params: dict[str, tuple[Any, Any]] | None = None) -> list[Row]:
        with self.tx.execute(statement, parameters=params, settings=self.request_settings()) as results:
            rows = [
                {column.name: row[column.name] for column in result.columns}
                for result in results
                for row in result.rows
            ]
        return rows

    def parameters(self, table: str, values: Row) -> tuple[str, dict[str, tuple[Any, Any]]]:
        # Table and column identifiers are only static schema names.
        spec = TABLES[table]
        declarations = []
        params = {}
        for name, value in values.items():
            kind = spec.columns[name]
            optional = value is None
            if optional and name not in {"display_name", "revoked_at"}:
                raise broken()
            param_type = getattr(ydb.PrimitiveType, kind)
            if optional:
                param_type = ydb.OptionalType(param_type)
            declarations.append(f"DECLARE ${name} AS {kind}{'?' if optional else ''};")
            params[f"${name}"] = (value, param_type)
        return "\n".join(declarations), params

    def select(self, table: str, where: Row) -> list[Row]:
        decl, params = self.parameters(table, where)
        predicate = " AND ".join(f"{key} = ${key}" for key in where)
        if not predicate:
            raise broken()
        return self.rows(f"{decl}\nSELECT * FROM {table} WHERE {predicate};", params)

    def one(self, table: str, value: object) -> Row | None:
        rows = self.select(table, {TABLES[table].key: value})
        if len(rows) > 1:
            raise broken()
        return rows[0] if rows else None

    def insert(self, table: str, values: Row) -> None:
        spec = TABLES[table]
        if set(values) != set(spec.columns):
            raise broken()
        # Explicit absent-key read protects both optimistic conflict handling and
        # collision classification. INSERT never overwrites an existing key.
        if self.select(table, {key: values[key] for key in spec.keys}):
            raise KeyConflict()
        decl, params = self.parameters(table, values)
        columns = ", ".join(values)
        names = ", ".join(f"${name}" for name in values)
        self.rows(f"{decl}\nINSERT INTO {table} ({columns}) VALUES ({names});", params)

    def update(self, table: str, values: Row) -> None:
        if table not in {"users", "registration_sessions", "auth_sessions"}:
            raise broken()
        key = TABLES[table].key
        allowed = {
            "users": {"display_name", "updated_at"},
            "registration_sessions": {"next_step", "updated_at"},
            "auth_sessions": {"revoked_at"},
        }[table]
        if not set(values) - {key} <= allowed or key not in values:
            raise broken()
        if self.one(table, values[key]) is None:
            raise broken()
        decl, params = self.parameters(table, values)
        changes = ", ".join(f"{name} = ${name}" for name in values if name != key)
        self.rows(f"{decl}\nUPDATE {table} SET {changes} WHERE {key} = ${key};", params)

    def identity(self, user_id: UUID) -> tuple[Row, Row]:
        user = self.one("users", str(user_id))
        progress = self.one("registration_sessions", str(user_id))
        if user is None or progress is None:
            raise broken()
        if uuid_value(user["id"]) != user_id or uuid_value(progress["user_id"]) != user_id:
            raise broken()
        linked_id = telegram_id(user["telegram_user_id"])
        account = self.one("telegram_accounts", linked_id)
        if account is None or uuid_value(account["user_id"]) != user_id:
            raise broken()
        if telegram_id(account["telegram_user_id"]) != linked_id:
            raise broken()
        timestamp(account["created_at"])
        for row in (user, progress):
            timestamp(row["created_at"])
            timestamp(row["updated_at"])
        timestamp(progress["test_consent_at"])
        if progress["test_consent_version"] != TEST_CONSENT_VERSION:
            raise broken()
        name = user["display_name"]
        step = progress["next_step"]
        selection = self._selection(user_id)
        if name is None:
            if step != RegistrationStep.DISPLAY_NAME or selection is not None:
                raise broken()
        else:
            if not isinstance(name, str):
                raise broken()
            if step == RegistrationStep.ACADEMIC_GROUP:
                if selection is not None:
                    raise broken()
            elif step == RegistrationStep.UNIVERSITY_ACCOUNT:
                if selection is None:
                    raise broken()
            else:
                raise broken()
            try:
                valid = normalize_display_name(name) == name
            except Exception:
                raise broken() from None
            if not valid:
                raise broken()
        return user, progress

    def _selection(self, user_id: UUID) -> AcademicGroupSelection | None:
        row = self.one("registration_academic_groups", str(user_id))
        if row is None:
            return None
        institution = row["institution_id"]
        code = row["normalized_group_code"]
        version = row["selection_version"]
        if (
            uuid_value(row["user_id"]) != user_id
            or not isinstance(institution, str) or not valid_institution_id(institution)
            or not isinstance(code, str) or type(version) is not int or version != 1
        ):
            raise broken()
        try:
            if normalize_group_code(code) != code:
                raise broken()
        except RegistrationError:
            raise broken() from None
        return AcademicGroupSelection(
            AcademicGroup(uuid_value(row["academic_group_id"]), institution, code),
            version, timestamp(row["selected_at"]),
        )

    def get_group_selection(self, user_id: UUID) -> AcademicGroupSelection | None:
        self.identity(user_id)
        return self._selection(user_id)

    def confirm_group_selection(
        self, user_id: UUID, group: AcademicGroup, now: datetime
    ) -> AcademicGroupSelection:
        _, progress = self.identity(user_id)
        selected = self._selection(user_id)
        if selected is not None:
            if selected.group != group:
                raise RegistrationError(RegistrationCode.STEP_CONFLICT)
            return selected
        if progress["next_step"] != RegistrationStep.ACADEMIC_GROUP:
            raise RegistrationError(RegistrationCode.STEP_CONFLICT)
        if not valid_institution_id(group.institution_id) or normalize_group_code(group.group_code) != group.group_code:
            raise broken()
        self.insert("registration_academic_groups", {
            "user_id": str(user_id), "academic_group_id": str(group.id),
            "institution_id": group.institution_id, "normalized_group_code": group.group_code,
            "selection_version": 1, "selected_at": now,
        })
        self.update("registration_sessions", {
            "user_id": str(user_id), "next_step": RegistrationStep.UNIVERSITY_ACCOUNT.value,
            "updated_at": now,
        })
        return AcademicGroupSelection(group, 1, now)

    def auth(self, session_id: UUID) -> AuthSession:
        row = self.one("auth_sessions", str(session_id))
        if row is None or uuid_value(row["id"]) != session_id:
            raise broken()
        result = AuthSession(
            id=session_id, user_id=uuid_value(row["user_id"]),
            token_digest=digest(row["token_digest"]), proof_digest=digest(row["proof_digest"]),
            proof_valid_until=timestamp(row["proof_valid_until"]),
            scope=row["scope"], created_at=timestamp(row["created_at"]),
            expires_at=timestamp(row["expires_at"]),
            revoked_at=None if row["revoked_at"] is None else timestamp(row["revoked_at"]),
        )
        if result.scope != "registration" or result.expires_at <= result.created_at:
            raise broken()
        token = self.one("auth_token_keys", result.token_digest)
        proof = self.one("consumed_proofs", result.proof_digest)
        if (
            token is None or proof is None
            or uuid_value(token["session_id"]) != session_id
            or uuid_value(proof["session_id"]) != session_id
            or digest(token["token_digest"]) != result.token_digest
            or digest(proof["proof_digest"]) != result.proof_digest
            or timestamp(proof["proof_valid_until"]) != result.proof_valid_until
        ):
            raise broken()
        return result

    def find_session(self, token_digest: bytes | None) -> AuthSession | None:
        if token_digest is None:
            return None
        row = self.one("auth_token_keys", digest(token_digest))
        if row is None:
            return None
        auth = self.auth(uuid_value(row["session_id"]))
        if auth.token_digest != token_digest:
            raise broken()
        return auth

    def find_proof(self, proof_digest: bytes) -> AuthSession | None:
        row = self.one("consumed_proofs", digest(proof_digest))
        if row is None:
            return None
        auth = self.auth(uuid_value(row["session_id"]))
        if auth.proof_digest != proof_digest:
            raise broken()
        return auth

    def get_or_create_identity(self, external_id: int, now: datetime) -> UUID:
        external_id = telegram_id(external_id)
        existing = self.one("telegram_accounts", external_id)
        if existing is not None:
            user_id = uuid_value(existing["user_id"])
            user, _ = self.identity(user_id)
            if user["telegram_user_id"] != external_id:
                raise broken()
            return user_id
        user_id = uuid4()
        self.insert("users", {
            "id": str(user_id), "telegram_user_id": external_id, "display_name": None,
            "created_at": now, "updated_at": now,
        })
        self.insert("telegram_accounts", {
            "telegram_user_id": external_id, "user_id": str(user_id), "created_at": now,
        })
        self.insert("registration_sessions", {
            "user_id": str(user_id), "next_step": RegistrationStep.DISPLAY_NAME.value,
            "test_consent_version": TEST_CONSENT_VERSION, "test_consent_at": now,
            "created_at": now, "updated_at": now,
        })
        return user_id

    def add_session(self, auth: AuthSession) -> None:
        self.insert("auth_sessions", {
            "id": str(auth.id), "user_id": str(auth.user_id),
            "token_digest": digest(auth.token_digest), "proof_digest": digest(auth.proof_digest),
            "proof_valid_until": auth.proof_valid_until, "scope": auth.scope,
            "created_at": auth.created_at, "expires_at": auth.expires_at,
            "revoked_at": auth.revoked_at,
        })
        self.insert("auth_token_keys", {
            "token_digest": auth.token_digest, "session_id": str(auth.id),
        })
        self.insert("consumed_proofs", {
            "proof_digest": auth.proof_digest, "session_id": str(auth.id),
            "proof_valid_until": auth.proof_valid_until,
        })

    def state(self, auth: AuthSession) -> RegistrationState:
        user, progress = self.identity(auth.user_id)
        selection = self._selection(auth.user_id)
        return RegistrationState(
            auth.user_id, auth.id, user["display_name"],
            RegistrationStep(progress["next_step"]), auth.expires_at,
            selection.group if selection is not None else None,
        )

    def save_name(self, user_id: UUID, name: str, now: datetime) -> None:
        user, progress = self.identity(user_id)
        changed = user["display_name"] != name
        if changed:
            self.update("users", {"id": str(user_id), "display_name": name, "updated_at": now})
        if changed or progress["next_step"] == RegistrationStep.DISPLAY_NAME:
            step = RegistrationStep(progress["next_step"])
            if step == RegistrationStep.DISPLAY_NAME:
                step = RegistrationStep.ACADEMIC_GROUP
            self.update("registration_sessions", {
                "user_id": str(user_id), "next_step": step.value, "updated_at": now,
            })

    def revoke_session(self, session_id: UUID, now: datetime) -> None:
        self.update("auth_sessions", {"id": str(session_id), "revoked_at": now})
