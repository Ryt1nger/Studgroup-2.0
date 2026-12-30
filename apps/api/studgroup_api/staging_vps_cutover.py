"""Explicit, owner-only VPS cutover of the already migrated staging pilot."""

import argparse
import http.client
import json
import ssl
from typing import Any

from studgroup_api.adapters.admin_diagnostics import Config
from studgroup_api.adapters.telegram_bot_api import TelegramBotAPI
from studgroup_api.adapters.telegram_live_config import TelegramLiveSettings
from studgroup_api.adapters.telegram_updates import ALLOWED_UPDATES
from studgroup_api.config import Settings
from studgroup_api.staging_targets import PILOT_BOT, PILOT_ORIGIN, VPS_PILOT_ORIGIN
from studgroup_api.storage.bootstrap_pg import PublicQueue
from studgroup_api.storage.bootstrap_ydb import TABLE, current_task, job_view
from studgroup_api.storage.database import Database
from studgroup_api.storage.ydb import YdbStore
from studgroup_api.storage.ydb_repository import YdbRepository, uuid_value

OLD_WEBHOOK = PILOT_ORIGIN + "/api/telegram/onboarding"
NEW_WEBHOOK = VPS_PILOT_ORIGIN + "/api/telegram/onboarding"


def require_pilot(settings: Settings, bot: TelegramLiveSettings) -> Config:
    owner = Config.from_env()
    if (settings.environment != "staging" or not settings.staging_vps_enabled
            or not settings.staging_owner_only or not settings.staging_client
            or not settings.staging_identity_enabled or not bot.test_bot_enabled
            or bot.username().lower() != PILOT_BOT or owner is None
            or settings.pilot_telegram_ids() != frozenset({owner.admin_id})):
        raise RuntimeError("Not the approved VPS owner pilot")
    TelegramBotAPI(bot).verify_identity(startup=True)
    return owner


def inspect_queues(settings: Settings, owner: Config) -> dict[str, Any]:
    """Only boolean flags and bounded state/attempt counts; no user or group identifiers."""
    store = YdbStore(settings, worker=True)
    db = Database(settings)
    try:
        store.check(budget=18)
        db.check()

        def read(repo: YdbRepository) -> tuple[dict[str, Any], Any]:
            store.check_version(repo)
            account = repo.one("telegram_accounts", owner.admin_id)
            if account is None:
                return {"identity_present": False, "registration_complete": False}, None
            uid = uuid_value(account["user_id"])
            completion = repo.one("registration_completions", str(uid))
            selected = repo.get_group_selection(uid)
            personal = repo.one(TABLE, str(uid))
            view = job_view(personal)
            task = current_task(repo, uid)
            return {
                "identity_present": True, "registration_complete": completion is not None,
                "group_selected": selected is not None, "current_lk_task": task is not None,
                "personal_status": view.status.value, "personal_attempts": view.attempts,
                "personal_error": view.error_code, "personal_job_present": personal is not None,
            }, selected.group.id if selected is not None else None

        summary, gid = store.run_native(read)
        if gid is not None:
            job, _ = PublicQueue(db, require_payload=True).snapshot(gid)
            summary.update(public_status=job.status.value, public_attempts=job.attempts,
                           public_error=job.error_code)
        return summary
    finally:
        store.close()
        db.close()


def telegram(bot: TelegramLiveSettings, method: str, data: dict[str, Any]) -> Any:
    if method not in {"getWebhookInfo", "setWebhook", "getChatMenuButton", "setChatMenuButton"}:
        raise RuntimeError("Invalid Telegram cutover action")
    conn = http.client.HTTPSConnection("api.telegram.org", timeout=12, context=ssl.create_default_context())
    try:
        conn.request("POST", f"/bot{bot.token()}/{method}", json.dumps(data).encode(),
                     {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError("Telegram request failed")
        result = json.loads(response.read(65536))
        if result.get("ok") is not True:
            raise RuntimeError("Telegram request rejected")
        return result["result"]
    except Exception:
        raise RuntimeError("Telegram cutover unavailable") from None
    finally:
        conn.close()


def switch(bot: TelegramLiveSettings, owner: Config) -> None:
    existing = telegram(bot, "getWebhookInfo", {})
    if existing.get("url") not in {OLD_WEBHOOK, NEW_WEBHOOK}:
        raise RuntimeError("Unexpected existing webhook")
    # Owner-only menu; public menu and other chats are untouched.
    if telegram(bot, "setChatMenuButton", {"chat_id": owner.admin_id,
            "menu_button": {"type": "web_app", "text": "StudGroup", "web_app": {"url": VPS_PILOT_ORIGIN}}}) is not True:
        raise RuntimeError("Owner menu not updated")
    menu = telegram(bot, "getChatMenuButton", {"chat_id": owner.admin_id})
    if menu.get("type") != "web_app" or menu.get("web_app", {}).get("url") != VPS_PILOT_ORIGIN:
        raise RuntimeError("Owner menu verification failed")
    if telegram(bot, "setWebhook", {"url": NEW_WEBHOOK, "secret_token": bot.secret(),
            "drop_pending_updates": False, "allowed_updates": list(ALLOWED_UPDATES)}) is not True:
        raise RuntimeError("Webhook update failed")
    info = telegram(bot, "getWebhookInfo", {})
    if info.get("url") != NEW_WEBHOOK or set(info.get("allowed_updates", [])) != set(ALLOWED_UPDATES):
        raise RuntimeError("Webhook verification failed")
    print("sg.vps.webhook_and_owner_menu_verified", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("audit", "switch"))
    args = parser.parse_args()
    try:
        settings, bot = Settings(), TelegramLiveSettings()
        owner = require_pilot(settings, bot)
        print(json.dumps({"queue_audit": inspect_queues(settings, owner)}, ensure_ascii=False), flush=True)
        if args.action == "switch":
            switch(bot, owner)
    except Exception:
        raise SystemExit("sg.vps.cutover_failed") from None


if __name__ == "__main__":
    main()
