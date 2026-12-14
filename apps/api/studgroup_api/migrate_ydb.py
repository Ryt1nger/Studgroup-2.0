"""Explicit migration command for the isolated YDB schema."""

from time import monotonic, sleep

import ydb

from studgroup_api.config import Settings
from studgroup_api.observability import configure_logging, emit_event, emit_failure
from studgroup_api.storage.ydb import YdbStore
from studgroup_api.storage.ydb_schema import VERSION


def migrate_isolated(store: YdbStore, *, through: int = VERSION) -> None:
    # Discovery can complete before the local node binds its storage pools.
    # Only this specific known startup error is retried, outside the API.
    deadline = monotonic() + 45.0
    for attempt in range(10):
        try:
            store.migrate(through=through)
            return
        except ydb.BadRequest as exc:
            if (
                "have storage pools at all" not in str(exc)
                or attempt == 9
                or monotonic() + 1.0 >= deadline
            ):
                raise
            emit_event("ydb.local_storage_initializing")
            sleep(1.0)


def main() -> None:
    configure_logging()
    store = None
    try:
        settings = Settings()
        # External schema changes require separate operator approval, not this CLI.
        if settings.environment not in {"test", "local"}:
            raise RuntimeError("Only isolated schema initialization is currently approved")
        store = YdbStore(settings)
        migrate_isolated(store)
    except Exception as exc:
        # Fixed categories, no exception messages, query parameters, paths or credentials.
        kind = "unexpected"
        for name in ("BadRequest", "SchemeError", "PreconditionFailed", "Unavailable",
                     "Aborted", "Timeout", "Undetermined", "InternalError"):
            if isinstance(exc, getattr(ydb, name, ())):
                kind = name
                break
        emit_event("ydb.migration_failed", error_kind=kind)
        emit_failure("api.startup_failed", exc)
        raise SystemExit("YDB migration failed; inspect configuration/schema safely") from None
    finally:
        if store is not None:
            store.close()
    print(f"YDB schema v{VERSION:04d} verified")


if __name__ == "__main__":
    main()
