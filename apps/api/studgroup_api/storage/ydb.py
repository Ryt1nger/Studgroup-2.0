"""Bounded native Query API transactions; the application owns retry policy."""

from collections.abc import Callable
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from random import uniform
from time import monotonic, sleep
from typing import Any, TypeVar

import ydb

from studgroup_api.adapters.admin_diagnostics import publish
from studgroup_api.adapters.yandex_iam import ServiceAccountCredentials
from studgroup_api.config import Settings
from studgroup_api.domain.health import DependencyUnavailable
from studgroup_api.domain.registration import PILOT_CONSENT_VERSION, TEST_CONSENT_VERSION
from studgroup_api.domain.registration_store import RegistrationRepository
from studgroup_api.observability import emit_event
from studgroup_api.storage.ydb_repository import KeyConflict, YdbRepository
from studgroup_api.storage.ydb_schema import (
    TABLES,
    VERSION,
    VERSIONS,
    SchemaVersion,
    describe_exact,
    ledger_prefix,
)

T = TypeVar("T")
BUDGET = 3.0
ATTEMPTS = 3


def remaining(deadline: float) -> float:
    left = deadline - monotonic()
    if left <= 0:
        raise DependencyUnavailable()
    return left


def request_settings(deadline: float) -> Any:
    return ydb.BaseRequestSettings().with_timeout(remaining(deadline))


class YdbDependencyUnavailable(DependencyUnavailable):
    def __init__(self, category: str) -> None:
        self.category = category
        super().__init__(category)


def classified_dependency(exc: Exception) -> YdbDependencyUnavailable:
    # Fixed categories only; never retain exception messages, query parameters, or URLs.
    if isinstance(exc, ydb.Overloaded):
        return YdbDependencyUnavailable("ydb_overloaded")
    if isinstance(exc, ydb.Timeout | ydb.DeadlineExceed | TimeoutError):
        return YdbDependencyUnavailable("ydb_timeout")
    if isinstance(exc, ydb.Unauthorized):
        return YdbDependencyUnavailable("ydb_unauthorized")
    if isinstance(exc, ydb.BadSession | ydb.SessionExpired | ydb.SessionBusy):
        return YdbDependencyUnavailable("ydb_session")
    if isinstance(exc, ydb.Unavailable | ydb.ConnectionError):
        return YdbDependencyUnavailable("ydb_connection")
    return YdbDependencyUnavailable("ydb_unknown")


class YdbStore:
    def __init__(self, settings: Settings, *, worker: bool = False) -> None:
        self.operation_budget = 8.0 if worker else BUDGET
        self.database = settings.ydb_database
        self.allow_prior_pilot = settings.staging_client
        self.lk_worker = settings.staging_lk_worker_enabled
        self.consent_version = (
            None if settings.registration_client_origin or settings.staging_client else
            PILOT_CONSENT_VERSION if settings.staging_identity_enabled else TEST_CONSENT_VERSION
        )
        self.driver: Any = None
        self.pool: Any = None
        if not settings.ydb_endpoint or not settings.ydb_database:
            return
        credentials: Any
        if settings.ydb_service_account_key_file is not None:
            credentials = ServiceAccountCredentials.from_file(settings.ydb_service_account_key_file)
        else:
            credentials = (
                ydb.AccessTokenCredentials(settings.ydb_access_token.get_secret_value())  # type: ignore[no-untyped-call]
                if settings.ydb_access_token is not None else ydb.AnonymousCredentials()  # type: ignore[no-untyped-call]
            )
        root_certificates = (
            Path(settings.ydb_ca_file).read_bytes() if settings.ydb_ca_file else None
        )
        self.driver = ydb.Driver(
            endpoint=settings.ydb_endpoint, database=settings.ydb_database,
            credentials=credentials, root_certificates=root_certificates,
        )
        try:
            self.pool = ydb.QuerySessionPool(self.driver, size=2 if worker else 5)
        except Exception:
            self.driver.stop()
            raise

    def close(self) -> None:
        try:
            if self.pool is not None:
                self.pool.stop()
        finally:
            if self.driver is not None:
                self.driver.stop()

    def connect(self, deadline: float) -> None:
        if self.driver is None or self.pool is None:
            raise DependencyUnavailable()
        try:
            self.driver.wait(timeout=remaining(deadline), fail_fast=True)
        except (ydb.Error, TimeoutError) as exc:
            raise classified_dependency(exc) from None

    def commit(self, tx: Any, deadline: float) -> None:
        # Explicit commit seam allows both sides of uncertain commit to be tested.
        tx.commit(settings=request_settings(deadline))

    def transaction_once(self, callback: Callable[[YdbRepository], T], deadline: float) -> T:
        with ExitStack() as stack:
            # Retry a transient driver or checkout failure once. No business
            # callback, transaction body or commit belongs in this loop.
            for attempt in range(2):
                try:
                    self.connect(deadline)
                    session = stack.enter_context(self.pool.checkout(timeout=remaining(deadline)))
                    break
                except (YdbDependencyUnavailable, ydb.Error, TimeoutError) as exc:
                    problem = exc if isinstance(exc, YdbDependencyUnavailable) else classified_dependency(exc)
                    if attempt or problem.category not in {"ydb_connection", "ydb_session"} or deadline - monotonic() < 0.3:
                        raise problem from None
                    sleep(0.08)
            tx = session.transaction(ydb.QuerySerializableReadWrite())  # type: ignore[no-untyped-call]
            try:
                tx.begin(settings=request_settings(deadline))
                repo = YdbRepository(tx, lambda: request_settings(deadline), self.consent_version,
                                     allow_prior_pilot=self.allow_prior_pilot, lk_worker=self.lk_worker)
                result = callback(repo)
                self.commit(tx, deadline)
                for code, run in repo.notices:
                    publish(code, run=run)
            except BaseException:
                # Best effort bounded rollback; failure to roll back is not a
                # basis to retry an ambiguous commit. Preserve original error.
                try:
                    tx.rollback(settings=request_settings(deadline))
                except Exception:
                    pass
                raise
            return result

    def run_transaction(
        self, callback: Callable[[RegistrationRepository], T], *, deadline: float | None = None
    ) -> T:
        def validated(repo: YdbRepository) -> T:
            self.check_version(repo)
            if isinstance(repo, YdbRepository):
                repo.reuse_snapshot_reads()
            return callback(repo)

        # Respect an explicit application deadline, still cap the entire
        # retry loop. Ordinary transactions and readiness retain 3 seconds.
        until = monotonic() + (8.0 if deadline is not None else BUDGET)
        return self.run_native(validated, deadline=min(until, deadline) if deadline is not None else until)

    def run_native(self, callback: Callable[[YdbRepository], T], *, deadline: float | None = None) -> T:
        until = deadline if deadline is not None else monotonic() + self.operation_budget
        for attempt in range(ATTEMPTS):
            try:
                return self.transaction_once(callback, until)
            except (ydb.Aborted, KeyConflict):
                # Confirmed aborted transaction or absent-key collision only.
                # All reads and business checks are repeated on a new tx.
                if attempt + 1 == ATTEMPTS:
                    raise DependencyUnavailable() from None
                sleep(min(uniform(0.005, 0.025) * (attempt + 1), remaining(until)))
            except ydb.PreconditionFailed:
                # INSERT was preceded by an absent-key check; a competing
                # insert may win. Re-read all guards and identity in a new tx.
                if attempt + 1 == ATTEMPTS:
                    raise RuntimeError("YDB precondition failure") from None
                sleep(min(uniform(0.005, 0.025), remaining(until)))
            except (ydb.Error, TimeoutError) as exc:
                # Including UNDETERMINED, transport/timeout during commit.
                # Never reissue or return the raw token when outcome is unknown.
                raise classified_dependency(exc) from None
        raise DependencyUnavailable()

    def verify_schema(self, deadline: float, *, through: int = VERSION) -> None:
        self.connect(deadline)
        if self.database is None:
            raise DependencyUnavailable()
        # Direct metadata session, not TableClient.describe_table (which hides
        # its own retry loop). One session for all metadata under one deadline.
        session = self.driver.table_client.session().create(settings=request_settings(deadline))
        try:
            for version in VERSIONS[:through]:
                for table in version.tables:
                    describe_exact(session, self.database, table, request_settings(deadline))
        finally:
            try:
                session.delete(settings=request_settings(deadline))
            except Exception:
                pass

    def read_version(self, repo: YdbRepository) -> int:
        rows = repo.rows(
            f"SELECT version, checksum, applied_at FROM schema_migrations ORDER BY version LIMIT {VERSION + 1};"
        )
        return ledger_prefix(rows)

    def check_version(self, repo: YdbRepository) -> None:
        try:
            if self.read_version(repo) != VERSION:
                raise DependencyUnavailable()
        except RuntimeError:
            raise DependencyUnavailable() from None

    def check(self, *, budget: float = BUDGET) -> None:
        deadline = monotonic() + budget
        try:
            self.verify_schema(deadline)
            self.run_native(self.check_version, deadline=deadline)
        except (ydb.Error, RuntimeError, TimeoutError):
            raise DependencyUnavailable() from None

    def create_table(self, name: str) -> None:
        emit_event(f"ydb.migration.table.{name}")
        deadline = monotonic() + 15.0
        with self.pool.checkout(timeout=remaining(deadline)) as session:
            with session.execute(TABLES[name].ddl, settings=request_settings(deadline)) as results:
                for _ in results:
                    pass

    def record_version(self, version: SchemaVersion) -> None:
        def record(repo: YdbRepository) -> None:
            current = self.read_version(repo)
            if current == version.version:
                return
            if current != version.version - 1:
                raise RuntimeError("YDB migration sequence changed")
            repo.insert("schema_migrations", {
                "version": version.version, "checksum": version.checksum,
                "applied_at": datetime.now(UTC),
            })

        self.run_native(record)

    def migrate(self, *, through: int = VERSION) -> None:
        """Explicit, single-operator additive migration; never run on startup."""
        if not 1 <= through <= VERSION:
            raise RuntimeError("Unknown YDB migration target")
        self.connect(monotonic() + 30.0)
        if self.database is None:
            raise DependencyUnavailable()
        # The ledger itself may be absent on a fresh install or partially
        # initialized. Verify its exact metadata BEFORE reading/writing it.
        self.create_table("schema_migrations")
        session_deadline = monotonic() + 15.0
        session = self.driver.table_client.session().create(settings=request_settings(session_deadline))
        try:
            describe_exact(session, self.database, "schema_migrations", request_settings(session_deadline))
        finally:
            try:
                session.delete(settings=request_settings(session_deadline))
            except Exception:
                pass
        current = self.run_native(self.read_version)
        if current > through:
            raise RuntimeError("YDB downgrade is not supported")
        # A recorded version must already be complete. Never silently recreate
        # a missing table from a recorded migration (possible data loss).
        if current:
            self.verify_schema(monotonic() + 15.0, through=current)
        for version in VERSIONS[current:through]:
            for name in version.tables:
                self.create_table(name)
            self.verify_schema(monotonic() + 15.0, through=version.version)
            # Unrecorded DDL may exist after interruption but must contain no
            # application data. Never re-stamp a lost history over existing rows.
            def verify_empty(repo: YdbRepository, pending: SchemaVersion = version) -> None:
                for name in pending.tables:
                    if name != "schema_migrations" and repo.rows(f"SELECT 1 AS row_exists FROM {name} LIMIT 1;"):
                        raise RuntimeError("Unrecorded YDB migration contains data")

            self.run_native(verify_empty)
            self.record_version(version)
        if through == VERSION:
            self.check()
        elif self.run_native(self.read_version) != through:
            raise RuntimeError("YDB migration target not recorded")
