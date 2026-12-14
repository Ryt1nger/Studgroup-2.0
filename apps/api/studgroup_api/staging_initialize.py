"""Explicit initialization restricted to the two owner-approved staging databases."""
from pathlib import Path
from time import monotonic

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import make_url

from studgroup_api.adapters.admin_diagnostics import flush
from studgroup_api.config import Settings
from studgroup_api.observability import configure_logging, emit_event, emit_failure
from studgroup_api.storage.database import Database
from studgroup_api.storage.ydb import YdbStore

PROJECT = "zxttqitwlcuezkjjooyi"
PG_HOST = "aws-0-eu-central-1.pooler.supabase.com"
YDB_ENDPOINT = "grpcs://ydb.serverless.yandexcloud.net:2135"
YDB_DATABASE = "/ru-central1/b1g2j5aq3pottf0mtttp/etnk9km1h33j15087bv1"
YDB_KEY = "/etc/secrets/ydb-key.json"
PG_CA = "/etc/secrets/supabase-ca.crt"
ALEMBIC_LOCK = 513258210


def guard(settings: Settings) -> None:
    url = make_url(settings.database_url.get_secret_value())
    if (
        settings.environment != "staging" or not settings.staging_initialize_schema
        or settings.registration_test_enabled
        or url.host != PG_HOST or url.port != 5432
        or url.username != "postgres." + PROJECT or url.database != "postgres"
        or not url.password or url.query.get("sslmode") != "verify-full"
        or settings.database_ca_file != PG_CA
        or settings.ydb_endpoint != YDB_ENDPOINT or settings.ydb_database != YDB_DATABASE
        or settings.ydb_service_account_key_file != YDB_KEY
        or settings.ydb_access_token is not None
    ):
        raise RuntimeError("Staging schema initialization target not approved")


def initialize(settings: Settings) -> None:
    guard(settings)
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
        emit_failure("api.startup_failed", exc)
        raise SystemExit("Staging initialization failed; inspect sanitized events") from None
    finally:
        flush()


if __name__ == "__main__":
    main()
