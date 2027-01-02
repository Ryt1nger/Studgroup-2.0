"""Explicit, owner-only VPS cutover of the already migrated staging pilot."""

import argparse
import http.client
import json
import ssl
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import bindparam, text

from studgroup_api.adapters.admin_diagnostics import Code, Config, personal_run, public_run
from studgroup_api.adapters.telegram_bot_api import TelegramBotAPI
from studgroup_api.adapters.telegram_live_config import TelegramLiveSettings
from studgroup_api.adapters.telegram_updates import ALLOWED_UPDATES
from studgroup_api.config import Settings
from studgroup_api.staging_targets import PILOT_BOT, PILOT_ORIGIN, VPS_PILOT_ORIGIN
from studgroup_api.storage.bootstrap_pg import PublicQueue
from studgroup_api.storage.bootstrap_ydb import TABLE, current_task, job_view, task_from, update_job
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


# An operator can explicitly replay only a failed, unmaterialized pilot task;
# a fresh credential submission remains required for rejected credentials.
RETRYABLE_PILOT_FAILURES = frozenset({
    "captcha_unavailable", "captcha_expired", "source_unavailable", "timeout", "lease_expired",
})


def retry_personal(repo: YdbRepository, uid: UUID, now: datetime) -> bool:
    row = repo.one(TABLE, str(uid))
    task = current_task(repo, uid)
    if (row is None or task is None or task_from(row) != task
            or row["status"] != "failed" or row["error_code"] not in RETRYABLE_PILOT_FAILURES
            or row["data_revision"] or row["verification_revision"] or row["enrollment_revision"]
            or repo.one("lk_browser_sessions", str(uid)) is not None
            or repo.one("personal_collection", str(uid)) is not None):
        return False
    update_job(repo, uid, status="queued", stage="waiting", attempts=0, error_code="",
               lease_token="", available_at=now, lease_until=now, updated_at=now)
    repo.notices.append((Code.LK_QUEUED, personal_run(uid, task.account_revision, task.selection_version)))
    return True


def retry_failed(settings: Settings, owner: Config, scope: str) -> bool:
    if scope not in {"retry-public", "retry-personal"}:
        raise RuntimeError("Invalid retry scope")
    store = YdbStore(settings, worker=True)
    db = Database(settings)
    try:
        store.check(budget=18)
        db.check()

        def selected(repo: YdbRepository) -> tuple[bool, UUID | None]:
            store.check_version(repo)
            account = repo.one("telegram_accounts", owner.admin_id)
            if account is None:
                return False, None
            uid = uuid_value(account["user_id"])
            if repo.one("registration_completions", str(uid)) is not None:
                return False, None
            group = repo.get_group_selection(uid)
            if group is None:
                return False, None
            if scope == "retry-personal":
                return retry_personal(repo, uid, datetime.now(UTC)), None
            return False, group.group.id

        done, gid = store.run_native(selected)
        if gid is None:
            return done
        with db.transaction() as session:
            result = session.execute(text("""
                UPDATE studgroup_product.public_bootstrap_jobs j
                SET status='queued',stage='waiting',attempts=0,error_code='',lease_token='',
                    available_at=now(),lease_until=now(),updated_at=now()
                WHERE group_id=:gid AND status='failed' AND error_code IN :errors
                    AND data_revision='' AND EXISTS (SELECT 1
                        FROM studgroup_product.academic_groups g
                        WHERE g.id=j.group_id AND g.status <> 'archived')
                RETURNING group_id
            """).bindparams(bindparam("errors", expanding=True)),
                {"gid": gid, "errors": tuple(sorted(RETRYABLE_PILOT_FAILURES))})
            if result.scalar_one_or_none() is None:
                return False
            session.info.setdefault("sg_notices", []).append((Code.PUBLIC_SCHEDULE_QUEUED, public_run(gid)))
            return True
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
    if menu.get("type") != "web_app" or str(menu.get("web_app", {}).get("url", "")).rstrip("/") != VPS_PILOT_ORIGIN:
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
    parser.add_argument("action", choices=("audit", "switch", "retry-public", "retry-personal"))
    args = parser.parse_args()
    try:
        settings, bot = Settings(), TelegramLiveSettings()
        owner = require_pilot(settings, bot)
        print(json.dumps({"queue_audit": inspect_queues(settings, owner)}, ensure_ascii=False), flush=True)
        if args.action == "switch":
            switch(bot, owner)
        elif args.action.startswith("retry-"):
            print(json.dumps({"retry_queued": retry_failed(settings, owner, args.action)}), flush=True)
    except Exception:
        raise SystemExit("sg.vps.cutover_failed") from None


if __name__ == "__main__":
    main()
