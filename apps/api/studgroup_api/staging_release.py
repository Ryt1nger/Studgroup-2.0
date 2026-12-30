"""One-shot setup for the dedicated staging service. No secrets in diagnostics."""
import http.client
import json
import ssl
from time import monotonic
from typing import Any

from studgroup_api.adapters.telegram_bot_api import TelegramBotAPI
from studgroup_api.adapters.telegram_live_config import TelegramLiveSettings
from studgroup_api.adapters.telegram_updates import ALLOWED_UPDATES
from studgroup_api.config import Settings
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


def release(settings: Settings, bot: TelegramLiveSettings) -> None:
    if (settings.environment != "staging" or not settings.staging_client
            or not settings.staging_identity_enabled or not bot.test_bot_enabled
            or bot.username().lower() != PILOT_BOT):
        raise RuntimeError("Staging release is disabled")
    TelegramBotAPI(bot).verify_identity(startup=True)
    print("sg.release.bot_identity_verified", flush=True)
    existing = telegram(bot, "getWebhookInfo", {})
    if existing.get("url") not in {"", URL}:
        raise RuntimeError("Another webhook is active")
    print("sg.release.webhook_target_checked", flush=True)
    db = Database(settings)
    try:
        db.check()
    finally:
        db.close()
    print("sg.release.postgres_checked", flush=True)
    store = YdbStore(settings)
    try:
        store.connect(monotonic() + 30)
        version = store.run_native(store.read_version)
        if version not in {5, 6, 7, 8, 9}:
            raise RuntimeError("Unexpected database history")
        print(f"sg.release.schema_before={version}", flush=True)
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
