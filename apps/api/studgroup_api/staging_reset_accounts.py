"""Explicit one-time owner-requested reset of dedicated staging identities."""
from time import monotonic

from studgroup_api.config import Settings
from studgroup_api.staging_targets import YDB_DATABASE, YDB_ENDPOINT
from studgroup_api.storage.ydb import YdbStore, remaining, request_settings
from studgroup_api.storage.ydb_repository import YdbRepository
from studgroup_api.storage.ydb_schema import TABLES

# Do not touch the migration ledger, public academic data or group-level
# Telegram event deduplication. Retain proof digests until their expiry.
RESET_ID = "owner-reset-20261218-b"
RESET_TABLES = (
    "registration_completions",
    "client_enrollment",
    "personal_bootstrap_jobs",
    "telegram_onboarding",
    "telegram_synthetic_prerequisites",
    "telegram_member_epochs",
    "telegram_group_memberships",
    "telegram_active_connection_attempts",
    "telegram_connection_token_keys",
    "telegram_connection_start_events",
    "telegram_connection_attempts",
    "university_account_operations",
    "consent_records",
    "university_account_secrets",
    "university_account_state",
    "registration_academic_groups",
    "auth_token_keys",
    "auth_sessions",
    "registration_sessions",
    "telegram_accounts",
    "users",
)


def reset(settings: Settings) -> None:
    if (
        settings.environment != "staging"
        or not settings.staging_client
        or not settings.staging_identity_enabled
        or settings.ydb_database != YDB_DATABASE
        or settings.ydb_endpoint != YDB_ENDPOINT
        or not set(RESET_TABLES) <= TABLES.keys()
    ):
        raise RuntimeError("Reset target rejected")
    store = YdbStore(settings)
    try:
        deadline = monotonic() + 30
        store.verify_schema(deadline)
        store.run_native(store.check_version, deadline=deadline)
        # Separate maintenance receipt; the versioned product schema is unchanged.
        deadline = monotonic() + 15
        with store.pool.checkout(timeout=remaining(deadline)) as session:
            with session.execute(
                "CREATE TABLE IF NOT EXISTS staging_account_reset_receipts "
                "(request_id Utf8 NOT NULL, PRIMARY KEY (request_id));",
                settings=request_settings(deadline),
            ) as results:
                for _ in results:
                    pass

        def erase(repo: YdbRepository) -> int | None:
            marker = repo.rows(
                f"SELECT request_id FROM staging_account_reset_receipts "
                f"WHERE request_id = '{RESET_ID}';"
            )
            if marker:
                return None
            before = int(repo.rows("SELECT COUNT(*) AS n FROM users;")[0]["n"])
            for table in RESET_TABLES:
                keys = ", ".join(TABLES[table].keys)
                repo.rows(f"DELETE FROM {table} ON SELECT {keys} FROM {table};")
            repo.rows(
                "DELETE FROM consumed_proofs ON SELECT proof_digest FROM consumed_proofs "
                "WHERE proof_valid_until < CurrentUtcTimestamp();"
            )
            repo.rows(
                f"INSERT INTO staging_account_reset_receipts (request_id) "
                f"VALUES ('{RESET_ID}');"
            )
            return before

        before = store.run_native(erase, deadline=monotonic() + 60)
        if before is None:
            print("sg.account_reset.already_applied", flush=True)
            return

        def verify(repo: YdbRepository) -> bool:
            return all(
                repo.rows(f"SELECT COUNT(*) AS n FROM {table};")[0]["n"] == 0
                for table in RESET_TABLES
            )

        if not store.run_native(verify, deadline=monotonic() + 45):
            raise RuntimeError("Account reset verification failed")
        print(f"sg.account_reset.verified users_removed={before} users_remaining=0", flush=True)
    finally:
        store.close()


if __name__ == "__main__":
    try:
        reset(Settings())
    except Exception as exc:
        raise SystemExit(f"sg.account_reset.failed:{type(exc).__name__}") from None
