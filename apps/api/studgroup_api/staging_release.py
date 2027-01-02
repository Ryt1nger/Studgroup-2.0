"""One-shot setup for the dedicated staging service. No secrets in diagnostics."""
import http.client
import json
import ssl
from pathlib import Path
from time import monotonic
from typing import Any

from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import text

from studgroup_api.adapters.telegram_bot_api import TelegramBotAPI
from studgroup_api.adapters.telegram_live_config import TelegramLiveSettings
from studgroup_api.adapters.telegram_updates import ALLOWED_UPDATES
from studgroup_api.config import Settings
from studgroup_api.staging_initialize import ALEMBIC_LOCK
from studgroup_api.staging_targets import PILOT_BOT, PILOT_ORIGIN
from studgroup_api.storage.database import Database
from studgroup_api.storage.ydb import YdbStore

URL = PILOT_ORIGIN + "/api/telegram/onboarding"


def telegram(bot: TelegramLiveSettings, method: str, data: dict[str, Any]) -> Any:
    if method not in {"getWebhookInfo", "setWebhook"} or bot.username().lower() != PILOT_BOT:
        raise RuntimeError("Unexpected Telegram target")
    client = http.client.HTTPSConnection("api.telegram.org", timeout=10, context=ssl.create_default_context())
    try:
        client.request("POST", f"/bot{bot.token()}/{method}", json.dumps(data).encode(),
                       {"Content-Type": "application/json"})
        response = client.getresponse()
        if response.status != 200:
            raise RuntimeError("Telegram API failure")
        body = json.loads(response.read(65536))
        if body.get("ok") is not True:
            raise RuntimeError("Telegram request rejected")
        return body["result"]
    finally:
        client.close()


def migrate_postgres(settings: Settings) -> None:
    """Only the reviewed additive 0005 migration, never a reset or downgrade."""
    db = Database(settings)
    try:
        with db.engine.connect() as lock:
            if not lock.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": ALEMBIC_LOCK}).scalar_one():
                raise RuntimeError("Another PostgreSQL migration is active")
            try:
                current = lock.execute(text("SELECT version_num FROM public.alembic_version")).scalar_one()
                if current not in {"0004_registration_bootstrap", "0005_public_schedule"}:
                    raise RuntimeError("Unexpected PostgreSQL migration history")
                ini = Path(__file__).resolve().parents[1] / "alembic.ini"
                if not ini.is_file():
                    ini = Path("/app/apps/api/alembic.ini")
                alembic = AlembicConfig(str(ini))
                alembic.set_main_option("script_location", str(ini.parent / "migrations"))
                if current == "0004_registration_bootstrap":
                    command.upgrade(alembic, "0005_public_schedule")
                with db.engine.begin() as conn:
                    # Supabase may apply default privileges to newly created
                    # tables. Revoke them explicitly without modifying old data.
                    conn.execute(text("REVOKE ALL ON studgroup_product.public_schedule FROM PUBLIC"))
                    for role in ("anon", "authenticated"):
                        if conn.execute(text("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=:role)"),
                                        {"role": role}).scalar_one():
                            conn.execute(text(f"REVOKE ALL ON studgroup_product.public_schedule FROM {role}"))
                    if conn.execute(text("SELECT version_num FROM public.alembic_version")).scalar_one() != "0005_public_schedule":
                        raise RuntimeError("PostgreSQL schema verification failed")
                command.check(alembic)
                db.check()
            finally:
                lock.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": ALEMBIC_LOCK})
    finally:
        db.close()


def release(settings: Settings, bot: TelegramLiveSettings) -> None:
    if (settings.environment != "staging" or settings.staging_vps_enabled or not settings.staging_client
            or not settings.staging_identity_enabled or not bot.test_bot_enabled
            or bot.username().lower() != PILOT_BOT):
        raise RuntimeError("Staging release is disabled")
    TelegramBotAPI(bot).verify_identity(startup=True)
    print("sg.release.bot_identity_verified", flush=True)
    existing = telegram(bot, "getWebhookInfo", {})
    if existing.get("url") not in {"", URL}:
        raise RuntimeError("Another webhook is active")
    print("sg.release.webhook_target_checked", flush=True)
    store = YdbStore(settings)
    try:
        store.connect(monotonic() + 30)
        version = store.run_native(store.read_version)
        if version not in {5, 6, 7, 8, 9}:
            raise RuntimeError("Unexpected database history")
        print(f"sg.release.schema_before={version}", flush=True)
        store.verify_schema(monotonic() + 30, through=version)
        migrate_postgres(settings)
        print("sg.release.postgres_v5_verified", flush=True)
        if version < 9:
            store.migrate(through=9)
        store.verify_schema(monotonic() + 30, through=9)
        if store.run_native(store.read_version) != 9:
            raise RuntimeError("Schema verification failed")
        print("sg.release.ydb_v9_verified", flush=True)
    finally:
        store.close()
    if telegram(bot, "setWebhook", {
        "url": URL, "secret_token": bot.secret(), "drop_pending_updates": False,
        "allowed_updates": list(ALLOWED_UPDATES),
    }) is not True:
        raise RuntimeError("Webhook configuration failed")
    info = telegram(bot, "getWebhookInfo", {})
    if info.get("url") != URL or set(info.get("allowed_updates", [])) != set(ALLOWED_UPDATES):
        raise RuntimeError("Webhook verification failed")
    print("sg.release.webhook_verified", flush=True)


if __name__ == "__main__":
    try:
        release(Settings(), TelegramLiveSettings())
    except Exception as exc:
        raise SystemExit(f"sg.release.failed:{type(exc).__name__}") from None
