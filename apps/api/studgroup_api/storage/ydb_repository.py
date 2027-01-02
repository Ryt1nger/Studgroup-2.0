"""All registration rows are accessed in a single native YDB transaction."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import ydb

from studgroup_api.adapters.admin_diagnostics import Code, personal_run
from studgroup_api.adapters.university_account_crypto import Envelope, WrappedKey
from studgroup_api.domain.academic_group import normalize_group_code, valid_institution_id
from studgroup_api.domain.bootstrap import PersonalTask
from studgroup_api.domain.registration import (
    MAX_TELEGRAM_ID,
    PILOT_CONSENT_VERSION,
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
from studgroup_api.domain.registration_store import SelectionRebind
from studgroup_api.domain.university_account import (
    AccountError,
    AccountState,
    AuthorizedContext,
    ConsentEvent,
    ConsentSlot,
    ConsentStatus,
    Operation,
    Purpose,
    check_revision,
    next_revision,
    validate_owner,
    view,
)
from studgroup_api.storage.ydb_schema import TABLES

if TYPE_CHECKING:
    from studgroup_api.application.university_account import Mutation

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
    def __init__(
        self, tx: Any, request_settings: Callable[[], Any],
        consent_version: str | None = TEST_CONSENT_VERSION, *, allow_prior_pilot: bool = False, lk_worker: bool = False,
    ) -> None:
        if consent_version not in {None, TEST_CONSENT_VERSION, PILOT_CONSENT_VERSION}:
            raise broken()
        self.lk_worker = lk_worker
        self.notices: list[tuple[Code, UUID]] = []
        self.tx = tx
        self.request_settings = request_settings
        self.consent_version = consent_version
        self.allow_prior_pilot = allow_prior_pilot
        # A repository lives for exactly one serializable transaction. Never
        # share results between requests, retries or authorization phases.
        self._reuse_reads = False
        self._snapshot: dict[tuple[str, object], Row | None] = {}

    def reuse_snapshot_reads(self) -> None:
        self._reuse_reads = True

    def rows(self, statement: str, params: dict[str, tuple[Any, Any]] | None = None) -> list[Row]:
        # Arbitrary SQL may write. Invalidate before executing, even on failure.
        self._snapshot.clear()
        return self._execute(statement, params)

    def _execute(self, statement: str, params: dict[str, tuple[Any, Any]] | None) -> list[Row]:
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
            if optional and (table, name) not in {
                ("registration_sessions", "test_consent_at"),
                ("registration_sessions", "test_consent_version"),
                ("users", "display_name"), ("auth_sessions", "revoked_at"),
                ("university_account_state", "verified_revision"),
                ("university_account_state", "storage_consent_event_id"),
                ("university_account_state", "access_consent_event_id"),
                ("consent_records", "related_acceptance_id"),
            }:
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
        key = TABLES[table].key
        if self._reuse_reads:
            lookup = (table, value)
            if lookup not in self._snapshot:
                decl, params = self.parameters(table, {key: value})
                result = self._execute(f"{decl}\nSELECT * FROM {table} WHERE {key} = ${key};", params)
                if len(result) > 1:
                    raise broken()
                self._snapshot[lookup] = result[0] if result else None
            row = self._snapshot[lookup]
            return None if row is None else dict(row)
        rows = self.select(table, {key: value})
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
        prior_pilot = (self.allow_prior_pilot and self.consent_version is None
                       and progress["test_consent_version"] == PILOT_CONSENT_VERSION)
        if self.consent_version is not None or prior_pilot:
            timestamp(progress["test_consent_at"])
        elif progress["test_consent_at"] is not None:
            raise broken()
        if not prior_pilot and progress["test_consent_version"] != self.consent_version:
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
            elif step in (RegistrationStep.UNIVERSITY_ACCOUNT, RegistrationStep.BOT_CONNECTION):
                if selection is None:
                    raise broken()
                if step == RegistrationStep.BOT_CONNECTION and not self.university_account_state(
                    user_id, selection.group.institution_id,
                ).saved:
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
            or not isinstance(code, str) or type(version) is not int or not 1 <= version <= (1 << 53) - 1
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

    def replace_group_selection(
        self, auth: AuthSession, expected: AcademicGroupSelection, group: AcademicGroup, now: datetime,
        rebind: SelectionRebind | None = None,
    ) -> AcademicGroupSelection:
        """Move the private collection context without transferring group authorization."""
        uid = auth.user_id
        _, progress = self.identity(uid)
        selected = self._selection(uid)
        if (self.consent_version is not None or selected != expected
                or progress["next_step"] not in {RegistrationStep.UNIVERSITY_ACCOUNT, RegistrationStep.BOT_CONNECTION}
                or group.institution_id != expected.group.institution_id
                or self.one("registration_completions", str(uid)) is not None
                or self.select("telegram_connection_attempts", {"user_id": str(uid)})
                or self.select("telegram_group_memberships", {"user_id": str(uid)})):
            raise RegistrationError(RegistrationCode.STEP_CONFLICT)
        if group == expected.group:
            return expected
        if not valid_institution_id(group.institution_id) or normalize_group_code(group.group_code) != group.group_code:
            raise broken()
        account = self.university_account_state(uid, expected.group.institution_id)
        version = next_revision(expected.version)
        step = RegistrationStep.UNIVERSITY_ACCOUNT
        if account.saved != (rebind is not None):
            raise RegistrationError(RegistrationCode.STEP_CONFLICT)
        if rebind is not None:
            owner = AuthorizedContext(uid, expected.group.institution_id, auth.id,
                                      expected.group.id, expected.version)
            if (owner != rebind.context or account.revision != rebind.revision
                    or self.university_account_envelope(owner, account.revision) != rebind.original):
                raise RegistrationError(RegistrationCode.STEP_CONFLICT)
            secret = rebind.replacement
            decl, params = self.parameters("university_account_secrets", {
                "user_id": str(uid), "nonce": secret.nonce, "ciphertext": secret.ciphertext,
                "kek_id": secret.wrapped_key.key_id, "kek_version": secret.wrapped_key.key_version,
                "wrapped_nonce": secret.wrapped_key.nonce, "wrapped_dek": secret.wrapped_key.ciphertext,
                "updated_at": now,
            })
            self.rows(decl + """
                UPDATE university_account_secrets SET nonce=$nonce, ciphertext=$ciphertext,
                kek_id=$kek_id, kek_version=$kek_version, wrapped_nonce=$wrapped_nonce,
                wrapped_dek=$wrapped_dek, updated_at=$updated_at WHERE user_id=$user_id;
            """, params)
            # Preserve lease, retry budget and personal data. Group-specific
            # enrollment proof and Telegram observations never cross selections.
            job = self.one("personal_bootstrap_jobs", str(uid))
            if job is not None:
                if (job["account_revision"] != account.revision or job["group_id"] != str(expected.group.id)
                        or job["selection_version"] != expected.version or job["institution_id"] != group.institution_id):
                    raise broken()
                decl, params = self.parameters("personal_bootstrap_jobs", {
                    "user_id": str(uid), "group_id": str(group.id), "selection_version": version,
                    "enrollment_revision": "",
                })
                self.rows(decl + """
                    UPDATE personal_bootstrap_jobs SET group_id=$group_id, selection_version=$selection_version,
                    enrollment_revision=$enrollment_revision WHERE user_id=$user_id;
                """, params)
            if self.lk_worker and job is not None:
                from studgroup_api.storage.bootstrap_ydb import update_job
                if job["status"] in {"running", "queued", "retry_wait"} and not job["verification_revision"]:
                    self.notices.append((Code.LK_CANCELLED, personal_run(uid, account.revision, expected.version)))
                self.notices.append((Code.LK_QUEUED, personal_run(uid, account.revision, version)))
                update_job(self, uid, status="queued", stage="waiting", attempts=0,
                           available_at=now, lease_until=now, lease_token="", error_code="",
                           data_revision="", verification_revision="", enrollment_revision="", updated_at=now)
                decl, params = self.parameters("university_account_state", {"user_id": str(uid)})
                self.rows(f"{decl} UPDATE university_account_state SET verified_revision=NULL WHERE user_id=$user_id;", params)
            step = RegistrationStep.BOT_CONNECTION
        for table in ("personal_collection", "lk_browser_sessions", "telegram_onboarding", "client_enrollment", "telegram_synthetic_prerequisites",
                      "registration_academic_groups"):
            decl, params = self.parameters(table, {"user_id": str(uid)})
            self.rows(f"{decl} DELETE FROM {table} WHERE user_id = $user_id;", params)
        self.insert("registration_academic_groups", {
            "user_id": str(uid), "academic_group_id": str(group.id),
            "institution_id": group.institution_id, "normalized_group_code": group.group_code,
            "selection_version": version, "selected_at": now,
        })
        self.update("registration_sessions", {
            "user_id": str(uid), "next_step": step.value,
            "updated_at": now,
        })
        return AcademicGroupSelection(group, version, now)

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
        session_id = uuid_value(row["session_id"])
        # Staging account reset removes sessions but retains unexpired proof
        # digests to prevent replay of a previously signed launch.
        if self.allow_prior_pilot and self.one("auth_sessions", str(session_id)) is None:
            raise RegistrationError(RegistrationCode.REPLAY)
        auth = self.auth(session_id)
        if auth.proof_digest != proof_digest:
            raise broken()
        return auth

    def identity_telegram_id(self, user_id: UUID) -> int:
        user, _ = self.identity(user_id)
        return telegram_id(user["telegram_user_id"])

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
            "test_consent_version": self.consent_version, "test_consent_at": now if self.consent_version else None,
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
        if self.lk_worker and self.consent_version is None:
            from studgroup_api.storage.bootstrap_ydb import refresh_authorization
            refresh_authorization(self, auth.user_id, auth.created_at)

    def state(self, auth: AuthSession) -> RegistrationState:
        user, progress = self.identity(auth.user_id)
        selection = self._selection(auth.user_id)
        step = RegistrationStep(progress["next_step"])
        if step == RegistrationStep.BOT_CONNECTION and selection is not None:
            lk = view(self.university_account_state(auth.user_id, selection.group.institution_id))
            if lk.storage_consent_status != ConsentStatus.ACCEPTED or lk.access_consent_status != ConsentStatus.ACCEPTED:
                step = RegistrationStep.UNIVERSITY_ACCOUNT
        completion = self.one("registration_completions", str(auth.user_id))
        if completion is not None:
            if (
                selection is None or uuid_value(completion["user_id"]) != auth.user_id
                or uuid_value(completion["group_id"]) != selection.group.id
                or completion["selection_version"] != selection.version
            ):
                raise broken()
            timestamp(completion["completed_at"])
            step = RegistrationStep.COMPLETED
        job = self.one("personal_bootstrap_jobs", str(auth.user_id)) if selection is not None else None
        return RegistrationState(
            auth.user_id, auth.id, user["display_name"],
            step, auth.expires_at,
            selection.group if selection is not None else None,
            registration_complete=completion is not None,
            preparation_receipt=job is not None and job["status"] == "succeeded",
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


    def _lk_consent(self, row: Row, purpose: Purpose) -> ConsentSlot:
        prefix = "storage" if purpose == Purpose.STORAGE else "access"
        status = ConsentStatus(row[f"{prefix}_consent_status"])
        event_id = row[f"{prefix}_consent_event_id"]
        if event_id is None:
            return ConsentSlot(status)
        event = self.one("consent_records", str(uuid_value(event_id)))
        if event is None or event["synthetic"] != int(self.consent_version is not None):
            raise broken()
        return ConsentSlot(status, ConsentEvent(
            uuid_value(event["event_id"]), uuid_value(event["user_id"]),
            event["institution_id"], uuid_value(event["auth_session_id"]),
            Purpose(event["purpose"]), event["document_version"], event["document_sha256"],
            event["event_type"], timestamp(event["recorded_at"]),
            uuid_value(event["operation_id"]),
            None if event["related_acceptance_id"] is None else uuid_value(event["related_acceptance_id"]),
            bool(event["synthetic"]),
        ))

    def university_account_state(self, user_id: UUID, institution_id: str) -> AccountState:
        row = self.one("university_account_state", str(user_id))
        secret = self.one("university_account_secrets", str(user_id))
        if row is None:
            if secret is not None:
                raise broken()
            return AccountState()
        if (uuid_value(row["user_id"]) != user_id or row["institution_id"] != institution_id
                or row["credentials_status"] not in {"saved", "not_saved"}):
            raise broken()
        timestamp(row["updated_at"])
        state = AccountState(
            row["revision"], row["credentials_status"] == "saved", row["verified_revision"],
            self._lk_consent(row, Purpose.STORAGE), self._lk_consent(row, Purpose.ACCESS),
        )
        validate_owner(state, AuthorizedContext(user_id, institution_id, UUID(int=0)))
        if state.saved != (secret is not None):
            raise broken()
        if secret is not None and (
            uuid_value(secret["user_id"]) != user_id
            or secret["institution_id"] != institution_id or secret["revision"] != state.revision
            or secret["envelope_version"] != 1 or secret["algorithm"] != "AES-256-GCM"
            or not isinstance(secret["nonce"], bytes) or len(secret["nonce"]) != 12
            or not isinstance(secret["ciphertext"], bytes) or not 16 <= len(secret["ciphertext"]) <= 8192
            or not isinstance(secret["wrapped_nonce"], bytes) or len(secret["wrapped_nonce"]) != 12
            or not isinstance(secret["wrapped_dek"], bytes) or len(secret["wrapped_dek"]) != 48
            or not secret["kek_id"] or not secret["kek_version"]
        ):
            raise broken()
        return state

    def university_account_envelope(
        self, context: AuthorizedContext, expected_revision: int,
    ) -> Envelope:
        """Internal ciphertext-only read within the existing registration transaction.

        Caller must first obtain context through the shared session/group guard in
        this same transaction. No credential plaintext or external I/O here.
        """
        selection = self.get_group_selection(context.user_id)
        if (selection is None or selection.group.id != context.group_id
                or selection.version != context.selection_version
                or selection.group.institution_id != context.institution_id
                or context.institution_id != "ranepa"):
            raise RegistrationError(RegistrationCode.STEP_CONFLICT)
        state = self.university_account_state(context.user_id, context.institution_id)
        check_revision(state, expected_revision)
        status = view(state)
        if (not state.saved or status.storage_consent_status != ConsentStatus.ACCEPTED
                or status.access_consent_status != ConsentStatus.ACCEPTED):
            raise AccountError("university_consent_required")
        # State validates the matching envelope row in this same serializable
        # transaction. A second read cannot admit a newer credential revision.
        row = self.one("university_account_secrets", str(context.user_id))
        if row is None or row["revision"] != expected_revision:
            raise broken()
        return Envelope(
            row["nonce"], row["ciphertext"],
            WrappedKey(row["kek_id"], row["kek_version"], row["wrapped_nonce"], row["wrapped_dek"]),
            row["envelope_version"], row["algorithm"],
        )

    def university_account_operation(self, user_id: UUID, operation_id: UUID) -> Operation | None:
        row = self.one("university_account_operations", f"{user_id}:{operation_id}")
        if row is None:
            return None
        if (uuid_value(row["user_id"]) != user_id
                or uuid_value(row["operation_id"]) != operation_id
                or row["action"] not in {"save", "delete"}
                or type(row["expected_revision"]) is not int
                or type(row["applied_revision"]) is not int
                or not 0 <= row["expected_revision"] <= row["applied_revision"] <= (1 << 53) - 1
                or row["applied_revision"] - row["expected_revision"] not in {0, 1}
                or (row["action"] == "save" and row["applied_revision"] == row["expected_revision"])):
            raise broken()
        timestamp(row["recorded_at"])
        return Operation(operation_id, row["action"], row["expected_revision"], row["applied_revision"])

    def _lk_delete(self, table: str, user_id: UUID) -> None:
        if table not in {"university_account_state", "university_account_secrets", "lk_browser_sessions", "personal_collection"}:
            raise broken()
        decl, params = self.parameters(table, {"user_id": str(user_id)})
        self.rows(f"{decl} DELETE FROM {table} WHERE user_id = $user_id;", params)

    def apply_university_account(self, context: AuthorizedContext, mutation: "Mutation") -> None:
        user_id = context.user_id
        selection = self.get_group_selection(user_id)
        if (selection is None or selection.group.id != context.group_id
                or selection.version != context.selection_version
                or selection.group.institution_id != context.institution_id):
            raise RegistrationError(RegistrationCode.STEP_CONFLICT)
        prior = self.university_account_state(user_id, context.institution_id)
        op = mutation.operation
        check_revision(prior, op.expected_revision)
        if self.university_account_operation(user_id, op.operation_id) is not None:
            raise KeyConflict()
        now = datetime.now(UTC)
        self.insert("university_account_operations", {
            "operation_key": f"{user_id}:{op.operation_id}", "user_id": str(user_id),
            "operation_id": str(op.operation_id), "action": op.action,
            "expected_revision": op.expected_revision, "applied_revision": op.applied_revision,
            "recorded_at": now,
        })
        if mutation.progress_hint is None:
            if op.action != "delete" or prior.saved or mutation.state != prior or mutation.events:
                raise broken()
            return
        state = mutation.state
        validate_owner(state, context)
        if (state.revision != op.applied_revision or state.revision != prior.revision + 1
                or state.verified_revision is not None
                or state.saved != (mutation.envelope is not None)
                or len(mutation.events) != 2
                or {event.purpose for event in mutation.events} != {Purpose.STORAGE, Purpose.ACCESS}):
            raise broken()
        for event in mutation.events:
            if (event.user_id != user_id or event.institution_id != context.institution_id
                    or event.session_id != context.session_id or event.operation_id != op.operation_id
                    or event.synthetic is not (self.consent_version is not None)
                    or event.event_type != ("accepted" if state.saved else "withdrawn")):
                raise broken()
            self.insert("consent_records", {
                "event_id": str(event.event_id), "user_id": str(event.user_id),
                "institution_id": event.institution_id, "auth_session_id": str(event.session_id),
                "purpose": event.purpose.value, "document_version": event.version,
                "document_sha256": event.document_sha256, "event_type": event.event_type,
                "recorded_at": event.recorded_at, "operation_id": str(event.operation_id),
                "related_acceptance_id": None if event.related_acceptance_id is None else str(event.related_acceptance_id),
                "synthetic": int(event.synthetic),
            })
        # Replace rows only within the same serializable transaction; no independent commit.
        self._lk_delete("personal_collection", user_id)
        self._lk_delete("lk_browser_sessions", user_id)
        self._lk_delete("university_account_secrets", user_id)
        self._lk_delete("university_account_state", user_id)
        self.insert("university_account_state", {
            "user_id": str(user_id), "institution_id": context.institution_id,
            "revision": state.revision, "credentials_status": "saved" if state.saved else "not_saved",
            "verified_revision": None, "storage_consent_status": state.storage.status.value,
            "storage_consent_event_id": str(state.storage.acceptance.event_id) if state.storage.acceptance else None,
            "access_consent_status": state.access.status.value,
            "access_consent_event_id": str(state.access.acceptance.event_id) if state.access.acceptance else None,
            "updated_at": now,
        })
        envelope = mutation.envelope
        if envelope is not None:
            self.insert("university_account_secrets", {
                "user_id": str(user_id), "institution_id": context.institution_id,
                "revision": state.revision, "envelope_version": envelope.version,
                "algorithm": envelope.algorithm, "nonce": envelope.nonce, "ciphertext": envelope.ciphertext,
                "kek_id": envelope.wrapped_key.key_id, "kek_version": envelope.wrapped_key.key_version,
                "wrapped_nonce": envelope.wrapped_key.nonce, "wrapped_dek": envelope.wrapped_key.ciphertext,
                "created_at": now, "updated_at": now,
            })
        # Queue generation is part of the same commit as credentials and consents.
        # Local import keeps the native repository and queue adapter acyclic.
        from studgroup_api.storage.bootstrap_ydb import replace_job

        replace_job(
            self,
            PersonalTask(user_id, selection.group.id, context.institution_id,
                         selection.version, state.revision) if state.saved else None,
            user_id, now,
        )
        status = view(state)
        step = RegistrationStep.BOT_CONNECTION if (
            state.saved and status.storage_consent_status == status.access_consent_status == ConsentStatus.ACCEPTED
        ) else RegistrationStep.UNIVERSITY_ACCOUNT
        self.update("registration_sessions", {
            "user_id": str(user_id), "next_step": step.value, "updated_at": now,
        })
