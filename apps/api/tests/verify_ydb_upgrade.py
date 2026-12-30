"""CI preflight on the freshly started isolated YDB only; not a production tool."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import ydb

from studgroup_api.config import Settings
from studgroup_api.domain.health import DependencyUnavailable
from studgroup_api.migrate_ydb import migrate_isolated
from studgroup_api.storage.ydb import YdbStore
from studgroup_api.storage.ydb_schema import VERSION, VERSIONS


def must_fail(check) -> None:
    try:
        check()
    except (DependencyUnavailable, RuntimeError, ydb.Error):
        return
    raise AssertionError("Incompatible schema unexpectedly accepted")


def main() -> None:
    settings = Settings()
    assert settings.environment == "test" and settings.ydb_database == "/local"
    store = YdbStore(settings)
    try:
        # Start from real v1, not a mock. A freshly created node has no users.
        migrate_isolated(store, through=1)
        assert store.run_native(store.read_version) == 1
        original = store.run_native(lambda repo: repo.one("schema_migrations", 1))
        assert original["checksum"] == VERSIONS[0].checksum
        must_fail(store.check)
        # Write one synthetic legacy identity via the v1 table layout.
        now = datetime.now(UTC)
        legacy_id = str(uuid4())
        legacy_telegram_id = (1 << 50) + int(uuid4().hex[:10], 16)

        def seed(repo):
            repo.insert("users", {
                "id": legacy_id, "telegram_user_id": legacy_telegram_id,
                "display_name": None, "created_at": now, "updated_at": now,
            })
            repo.insert("telegram_accounts", {
                "telegram_user_id": legacy_telegram_id, "user_id": legacy_id, "created_at": now,
            })
            repo.insert("registration_sessions", {
                "user_id": legacy_id, "next_step": "display_name",
                "test_consent_version": "identity-profile-test-v1",
                "test_consent_at": now, "created_at": now, "updated_at": now,
            })

        store.run_native(seed)
        # Simulate process interruption after DDL, before writing v2 ledger.
        store.create_table("registration_academic_groups")
        must_fail(store.check)
        migrate_isolated(store, through=2)
        assert store.run_native(store.read_version) == 2
        v2 = store.run_native(lambda repo: repo.one("schema_migrations", 2))
        assert v2["checksum"] == VERSIONS[1].checksum
        must_fail(store.check)
        # Partial unrecorded v3 DDL must resume without modifying v1/v2 history.
        store.create_table("university_account_state")
        must_fail(store.check)
        store.migrate(through=3)
        assert store.run_native(store.read_version) == 3
        v3 = store.run_native(lambda repo: repo.one("schema_migrations", 3))
        store.create_table("telegram_connection_attempts")
        must_fail(store.check)
        store.migrate(through=4)
        assert store.run_native(store.read_version) == 4
        v4 = store.run_native(lambda repo: repo.one("schema_migrations", 4))
        store.create_table("personal_bootstrap_jobs")
        must_fail(store.check)
        store.migrate(through=5)
        v5 = store.run_native(lambda repo: repo.one("schema_migrations", 5))
        assert store.run_native(store.read_version) == 5
        for target in (6, 7, 8):
            store.migrate(through=target)
            assert store.run_native(store.read_version) == target
            assert store.run_native(lambda repo: repo.one("schema_migrations", 5)) == v5
        store.migrate()
        assert store.run_native(lambda repo: repo.one("schema_migrations", 4)) == v4
        assert store.run_native(store.read_version) == VERSION
        assert store.run_native(lambda repo: repo.one("schema_migrations", 3)) == v3
        assert store.run_native(lambda repo: repo.one("schema_migrations", 2)) == v2
        assert store.run_native(lambda repo: repo.one("schema_migrations", 1)) == original
        assert store.run_native(lambda repo: repo.get_group_selection(UUID(legacy_id))) is None
        store.migrate()
        assert store.run_native(lambda repo: repo.one("schema_migrations", 1)) == original
        # Recorded missing table must never be repaired by the migrator.
        assert not store.run_native(lambda repo: repo.rows("SELECT * FROM registration_academic_groups LIMIT 1;"))
        with store.pool.checkout(timeout=5) as session:
            with session.execute("DROP TABLE registration_academic_groups;") as results:
                for _ in results:
                    pass
        try:
            must_fail(store.check)
            must_fail(store.migrate)
        finally:
            # Test-owned empty table only; explicit repair of this injected fault.
            store.create_table("registration_academic_groups")
        store.check()
        print("YDB v1->v2->v3->v4->v5, immutable checksum, partial DDL recovery and recorded missing table: PASS")
    finally:
        store.close()


if __name__ == "__main__":
    main()
