"""Explicit initialization restricted to the two owner-approved staging databases."""
from pathlib import Path
from stat import S_ISREG
from time import monotonic

from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.engine import make_url

from studgroup_api.adapters.admin_diagnostics import flush
from studgroup_api.config import Settings
from studgroup_api.observability import configure_logging, emit_event, emit_failure
from studgroup_api.staging_targets import (
    PG_CA,
    YDB_DATABASE,
    YDB_ENDPOINT,
    YDB_KEY,
    approved_postgres,
)
from studgroup_api.storage.database import Database
from studgroup_api.storage.ydb import YdbStore

ALEMBIC_LOCK = 513258210

# Match only fixed, reviewed validator messages. Never log Pydantic's input,
# error context, raw exception text, URLs, credentials or unknown locations.
CONFIG_REASONS = {
    "SG_DATABASE_URL must be a PostgreSQL DSN": "SG_DATABASE_URL:invalid_dsn",
    "SG_DATABASE_URL must use postgresql+psycopg with host and database": "SG_DATABASE_URL:driver_or_host",
    "Unsupported database connection options": "SG_DATABASE_URL:unsupported_options",
    "Staging/production PostgreSQL requires sslmode=verify-full": "SG_DATABASE_URL:sslmode",
    "Database CA file requires nonlocal DSN without a duplicate CA option": "SG_DATABASE_CA_FILE:duplicate_or_environment",
    "Local/test database must be on the isolated local network": "SG_ENVIRONMENT:local_network",
    "Local/test database must be named studgroup_test": "SG_ENVIRONMENT:local_database",
    "Schema initialization is staging-only": "SG_ENVIRONMENT:initialization_not_staging",
    "Incomplete YDB configuration": "SG_YDB:incomplete",
    "Invalid YDB endpoint": "SG_YDB_ENDPOINT:invalid",
    "Invalid YDB endpoint or database": "SG_YDB:endpoint_or_database",
    "Local/test YDB must use an isolated anonymous local database": "SG_YDB:local_only",
    "Nonlocal YDB requires TLS and explicit credentials": "SG_YDB:tls_or_credentials",
    "Service account credentials require the approved staging endpoint and secret file": "SG_YDB:service_account_configuration",
    "Closed pilot requires the approved staging databases": "SG_STAGING_IDENTITY_ENABLED:target_configuration",
    "Pilot allowlist requires an explicitly enabled closed pilot": "SG_STAGING_ALLOWED_TELEGRAM_IDS:pilot_disabled",
    "Registration requires isolated synthetic test configuration": "SG_REGISTRATION_TEST_ENABLED:invalid",
    "Synthetic LK keyring requires enabled test registration": "SG_REGISTRATION_TEST_LK_KEYRING:invalid_mode",
}
CONFIG_FIELDS = frozenset({
    "environment", "database_url", "database_ca_file", "ydb_endpoint",
    "ydb_database", "ydb_access_token", "ydb_ca_file",
    "ydb_service_account_key_file", "staging_initialize_schema",
    "staging_identity_enabled", "staging_allowed_telegram_ids",
    "registration_test_enabled", "registration_test_signing_key",
    "registration_test_origin", "registration_test_lk_keyring",
})


def configuration_reasons(exc: ValidationError) -> list[str]:
    reasons = set()
    for item in exc.errors(include_input=False, include_context=False, include_url=False):
        reason = CONFIG_REASONS.get(item["msg"].removeprefix("Value error, "))
        location = item["loc"]
        if reason is None and len(location) == 1 and location[0] in CONFIG_FIELDS:
            reason = "SG_" + str(location[0]).upper() + ":invalid_value"
        reasons.add(reason or "settings:unknown_validation")
    return sorted(reasons)



def guard(settings: Settings) -> None:
    url = make_url(settings.database_url.get_secret_value())
    if (
        settings.environment != "staging" or not settings.staging_initialize_schema
        or settings.registration_test_enabled or settings.staging_identity_enabled
        or not approved_postgres(url)
        or settings.database_ca_file != PG_CA
        or settings.ydb_endpoint != YDB_ENDPOINT or settings.ydb_database != YDB_DATABASE
        or settings.ydb_service_account_key_file != YDB_KEY
        or settings.ydb_access_token is not None
    ):
        raise RuntimeError("Staging schema initialization target not approved")


def secret_file_status(path: Path) -> str:
    # Metadata only: never read or log secret content or raw OSError messages.
    try:
        if not S_ISREG(path.stat().st_mode):
            return "not_regular"
        with path.open("rb"):
            pass
    except FileNotFoundError:
        return "missing"
    except PermissionError:
        return "permission_denied"
    except OSError:
        return "unavailable"
    return "readable"


def initialize(settings: Settings) -> None:
    guard(settings)
    unavailable = False
    for name, path in (("SG_DATABASE_CA_FILE", PG_CA), ("SG_YDB_SERVICE_ACCOUNT_KEY_FILE", YDB_KEY)):
        result = secret_file_status(Path(path))
        emit_event("staging.secret_file_checked", error_site=f"{name}:{result}")
        unavailable |= result != "readable"
    if unavailable:
        raise RuntimeError("Required staging secret files unavailable")
    # Verify both credentials before changing either database. No migration
    # targets are inferred from service names, environment defaults or old data.
    pg = Database(settings)
    try:
        ydb = YdbStore(settings)
        try:
            ydb.connect(monotonic() + 30.0)
            with pg.engine.connect() as lock:
                if not lock.execute(text("SELECT pg_try_advisory_lock(:key)"),
                                    {"key": ALEMBIC_LOCK}).scalar_one():
                    raise RuntimeError("Staging initializer already running")
                try:
                    emit_event("staging.postgres.migration_started")
                    ini = Path(__file__).resolve().parents[1] / "alembic.ini"
                    # A deployed wheel lives in site-packages. The Docker image
                    # retains the actual migration tree at /app/apps/api.
                    if not ini.is_file():
                        ini = Path("/app/apps/api/alembic.ini")
                    alembic = Config(str(ini))
                    alembic.set_main_option("script_location", str(ini.parent / "migrations"))
                    command.upgrade(alembic, "head")
                    # The existing Alembic ledger is in public; prevent public
                    # roles from reading or altering it and keep product schema private.
                    with pg.engine.begin() as conn:
                        conn.execute(text("ALTER TABLE public.alembic_version ENABLE ROW LEVEL SECURITY"))
                        conn.execute(text("REVOKE ALL ON public.alembic_version FROM PUBLIC, anon, authenticated"))
                        conn.execute(text("REVOKE ALL ON SCHEMA studgroup_product FROM PUBLIC, anon, authenticated"))
                        conn.execute(text("REVOKE ALL ON ALL TABLES IN SCHEMA studgroup_product FROM PUBLIC, anon, authenticated"))
                    pg.check()
                    emit_event("staging.postgres.migration_verified")
                    emit_event("staging.ydb.migration_started")
                    ydb.migrate()
                    ydb.check()
                    emit_event("staging.ydb.migration_verified")
                finally:
                    lock.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": ALEMBIC_LOCK})
        finally:
            ydb.close()
    finally:
        pg.close()


def main() -> None:
    configure_logging()
    try:
        initialize(Settings())
    except Exception as exc:
        if isinstance(exc, ValidationError):
            for reason in configuration_reasons(exc):
                emit_event("staging.configuration_invalid", error_kind="configuration_error",
                           error_site=reason)
        emit_failure("api.startup_failed", exc)
        raise SystemExit("Staging initialization failed; inspect sanitized events") from None
    finally:
        flush()


if __name__ == "__main__":
    main()
