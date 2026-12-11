"""Bounded native Query API transactions; the application owns retry policy."""

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from random import uniform
from time import monotonic, sleep
from typing import Any, TypeVar

import ydb

from studgroup_api.config import Settings
from studgroup_api.domain.health import DependencyUnavailable
from studgroup_api.domain.registration_store import RegistrationRepository
from studgroup_api.observability import emit_event
from studgroup_api.storage.ydb_repository import KeyConflict, YdbRepository
from studgroup_api.storage.ydb_schema import CHECKSUM, TABLES, VERSION, describe_exact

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


class YdbStore:
    def __init__(self, settings: Settings) -> None:
        self.database = settings.ydb_database
        self.driver: Any = None
        self.pool: Any = None
        if not settings.ydb_endpoint or not settings.ydb_database:
            return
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
            self.pool = ydb.QuerySessionPool(self.driver, size=5)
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
        except (ydb.Error, TimeoutError):
            raise DependencyUnavailable() from None

    def commit(self, tx: Any, deadline: float) -> None:
        # Explicit commit seam allows both sides of uncertain commit to be tested.
        tx.commit(settings=request_settings(deadline))

    def transaction_once(self, callback: Callable[[YdbRepository], T], deadline: float) -> T:
        self.connect(deadline)
        with self.pool.checkout(timeout=remaining(deadline)) as session:
            tx = session.transaction(ydb.QuerySerializableReadWrite())  # type: ignore[no-untyped-call]
            try:
                tx.begin(settings=request_settings(deadline))
                result = callback(YdbRepository(tx, lambda: request_settings(deadline)))
                self.commit(tx, deadline)
            except BaseException:
                # Best effort bounded rollback; failure to roll back is not a
                # basis to retry an ambiguous commit. Preserve original error.
                try:
                    tx.rollback(settings=request_settings(deadline))
                except Exception:
                    pass
                raise
            return result

    def run_transaction(self, callback: Callable[[RegistrationRepository], T]) -> T:
        def validated(repo: YdbRepository) -> T:
            self.check_version(repo)
            return callback(repo)

        return self.run_native(validated)

    def run_native(self, callback: Callable[[YdbRepository], T], *, deadline: float | None = None) -> T:
        until = deadline if deadline is not None else monotonic() + BUDGET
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
            except (ydb.Error, TimeoutError):
                # Including UNDETERMINED, transport/timeout during commit.
                # Never reissue or return the raw token when outcome is unknown.
                raise DependencyUnavailable() from None
        raise DependencyUnavailable()

    def verify_schema(self, deadline: float) -> None:
        self.connect(deadline)
        if self.database is None:
            raise DependencyUnavailable()
        # Direct metadata session, not TableClient.describe_table (which hides
        # its own retry loop). One session for all metadata under one deadline.
        session = self.driver.table_client.session().create(settings=request_settings(deadline))
        try:
            for table in TABLES:
                describe_exact(session, self.database, table, request_settings(deadline))
        finally:
            try:
                session.delete(settings=request_settings(deadline))
            except Exception:
                pass

    def check_version(self, repo: YdbRepository) -> None:
        rows = repo.rows("SELECT version, checksum, applied_at FROM schema_migrations LIMIT 2;")
        if (
            len(rows) != 1 or rows[0]["version"] != VERSION
            or rows[0]["checksum"] != CHECKSUM or rows[0]["applied_at"] is None
        ):
            raise DependencyUnavailable()

    def check(self) -> None:
        deadline = monotonic() + BUDGET
        try:
            self.verify_schema(deadline)
            self.run_native(self.check_version, deadline=deadline)
        except (ydb.Error, RuntimeError, TimeoutError):
            raise DependencyUnavailable() from None

    def migrate(self) -> None:
        """Explicit operator-only migration. Run once at a time."""
        # DDL runs separately, never inside registration requests or API startup.
        self.connect(monotonic() + 30.0)
        if self.database is None:
            raise DependencyUnavailable()
        for name, spec in TABLES.items():
            emit_event(f"ydb.migration.table.{name}")
            deadline = monotonic() + 15.0
            with self.pool.checkout(timeout=remaining(deadline)) as session:
                with session.execute(spec.ddl, settings=request_settings(deadline)) as results:
                    for _ in results:
                        pass
        emit_event("ydb.migration.verify_schema")
        self.verify_schema(monotonic() + 15.0)

        def record(repo: YdbRepository) -> None:
            rows = repo.rows("SELECT version, checksum, applied_at FROM schema_migrations LIMIT 2;")
            if rows:
                self.check_version(repo)
                return
            repo.insert("schema_migrations", {
                "version": VERSION, "checksum": CHECKSUM, "applied_at": datetime.now(UTC),
            })

        emit_event("ydb.migration.record_version")
        self.run_native(record)
        emit_event("ydb.migration.check")
        self.check()
