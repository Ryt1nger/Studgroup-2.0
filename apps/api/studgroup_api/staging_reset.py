"""One authorized staging reset. No HTTP entry point, no production or shared tables."""
import os
from datetime import UTC, datetime, timedelta
from time import monotonic

from studgroup_api.config import Settings
from studgroup_api.staging_targets import YDB_DATABASE, YDB_ENDPOINT
from studgroup_api.storage.ydb import YdbStore
from studgroup_api.storage.ydb_repository import YdbRepository, timestamp

CUTOFF = datetime(2026, 12, 15, 14, 42, tzinfo=UTC)
ACCOUNT_TABLES = (
    "client_enrollment", "telegram_onboarding", "registration_completions",
    "personal_bootstrap_jobs", "telegram_synthetic_prerequisites", "telegram_member_epochs",
    "telegram_group_memberships", "telegram_active_connection_attempts",
    "telegram_connection_token_keys", "telegram_connection_attempts",
    "university_account_operations", "consent_records", "university_account_secrets",
    "university_account_state", "registration_academic_groups", "consumed_proofs",
    "auth_token_keys", "auth_sessions", "registration_sessions", "telegram_accounts", "users",
)


def clear_accounts(repo: YdbRepository, cutoff: datetime, now: datetime) -> int:
    users = repo.rows("SELECT created_at FROM users LIMIT 101;")
    if len(users) > 100 or any(timestamp(row["created_at"]) > cutoff for row in users):
        raise RuntimeError("Account set changed")
    expiry = repo.rows("SELECT MAX(proof_valid_until) AS latest FROM consumed_proofs;")[0]["latest"]
    if expiry is not None and timestamp(expiry) >= now:
        raise RuntimeError("Wait for login proofs to expire")
    if now <= cutoff:
        raise RuntimeError("Invalid cutoff")
    for table in ACCOUNT_TABLES:
        repo.rows(f"DELETE FROM {table};")
    return len(users)


def verify_empty(repo: YdbRepository) -> None:
    for table in ACCOUNT_TABLES:
        if repo.rows(f"SELECT 1 AS present FROM {table} LIMIT 1;"):
            raise RuntimeError("Reset not confirmed")


def main() -> None:
    settings = Settings()
    commit = os.getenv("RENDER_GIT_COMMIT", "")
    now = datetime.now(UTC)
    if (settings.environment != "staging" or not settings.staging_identity_enabled
            or not settings.staging_client or settings.ydb_database != YDB_DATABASE
            or settings.ydb_endpoint != YDB_ENDPOINT
            or os.getenv("RENDER_SERVICE_ID") != "srv-dcfcdktg1s2s73a5ooig"
            or len(commit) != 40 or os.getenv("SG_RESET_1215_SHA") != commit
            or not CUTOFF < now < CUTOFF + timedelta(hours=2)):
        raise RuntimeError("Unapproved target")
    store = YdbStore(settings)
    try:
        store.connect(monotonic() + 30)
        store.run_native(store.check_version)
        store.verify_schema(monotonic() + 30, through=7)
        count = store.run_native(lambda repo: clear_accounts(repo, CUTOFF, now), deadline=monotonic() + 60)
        print(f"sg.reset.removed={count}", flush=True)
        store.run_native(verify_empty, deadline=monotonic() + 45)
        print("sg.reset.verified_empty", flush=True)
    finally:
        store.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit(f"sg.reset.failed:{type(exc).__name__}") from None
