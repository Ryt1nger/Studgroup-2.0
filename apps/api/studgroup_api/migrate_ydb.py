"""Explicit migration command for the isolated YDB schema."""

from studgroup_api.config import Settings
from studgroup_api.observability import configure_logging
from studgroup_api.storage.ydb import YdbStore


def main() -> None:
    configure_logging()
    store = None
    try:
        settings = Settings()
        # External schema changes require separate operator approval, not this CLI.
        if settings.environment not in {"test", "local"}:
            raise RuntimeError("Only isolated schema initialization is currently approved")
        store = YdbStore(settings)
        store.migrate()
    except Exception:
        raise SystemExit("YDB migration failed; inspect configuration/schema safely") from None
    finally:
        if store is not None:
            store.close()
    print("YDB schema v0001 verified")


if __name__ == "__main__":
    main()
