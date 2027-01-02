"""Explicitly enabled closed-pilot reports. Separate from redacted diagnostics."""

import http.client
import json
import ssl
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from studgroup_api.adapters.admin_diagnostics import BOT_USERNAME, HOST, Config, post
from studgroup_api.domain.bootstrap import PersonalResult, PersonalTask, PublicResult, PublicTask
from studgroup_api.observability import emit_event


def clean_schedule(value: str) -> dict[str, Any]:
    data = json.loads(value)
    # No LMS launch URLs or authentication-bearing identifiers leave the service.
    for row in data["lessons"]:
        row.pop("sdo", None)
    if not isinstance(data, dict):
        raise ValueError("Invalid report")
    return data


def send_document(config: Config, filename: str, data: dict[str, Any]) -> None:
    bot = post(config, "getMe", {}).get("result")
    if (not isinstance(bot, dict) or bot.get("is_bot") is not True
            or bot.get("id") != int(config.token.split(":", 1)[0])
            or str(bot.get("username", "")).lower() != BOT_USERNAME):
        raise RuntimeError("Wrong report bot")
    if filename not in {"public-schedule.json", "personal-academics.json"} or config.admin_id <= 0:
        raise ValueError("Invalid report destination")
    payload = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode()
    if len(payload) > 4_000_000:
        raise ValueError("Report exceeds limit")
    caption = (
        "Общее расписание группы. В файле собраны занятия с открытого сайта РАНХиГС."
        if filename == "public-schedule.json" else
        "Отчёт из личного кабинета. В файле собраны расписание, посещаемость и данные об учёбе."
    )
    boundary = uuid4().hex
    body = b"".join([
        f'--{boundary}\r\nContent-Disposition: form-data; name="caption"\r\n\r\n{caption}\r\n'.encode(),
        f'--{boundary}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{config.admin_id}\r\n'.encode(),
        f'--{boundary}\r\nContent-Disposition: form-data; name="protect_content"\r\n\r\ntrue\r\n'.encode(),
        f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{filename}"\r\nContent-Type: application/json\r\n\r\n'.encode(),
        payload, f"\r\n--{boundary}--\r\n".encode(),
    ])
    conn = http.client.HTTPSConnection(HOST, timeout=12, context=ssl.create_default_context())
    try:
        conn.request("POST", f"/bot{config.token}/sendDocument", body,
                     {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError("Report delivery rejected")
        reply = json.loads(response.read(65537))
        chat = reply.get("result", {}).get("chat", {})
        if (reply.get("ok") is not True or chat.get("id") != config.admin_id
                or chat.get("type") != "private"):
            raise RuntimeError("Report delivery not verified")
    except Exception:
        raise RuntimeError("Report delivery unavailable") from None
    finally:
        conn.close()


class OwnerReports:
    def __init__(self, config: Config, *, public_allowed: Callable[[PublicTask], bool],
                 personal_allowed: Callable[[PersonalTask], bool]) -> None:
        self.config = config
        self.public_allowed = public_allowed
        self.personal_allowed = personal_allowed

    def public(self, task: PublicTask, result: PublicResult) -> None:
        try:
            if self.public_allowed(task):
                send_document(self.config, "public-schedule.json", clean_schedule(result.payload))
                emit_event("worker.owner_public_report_sent")
        except Exception:
            emit_event("worker.owner_public_report_failed")

    def personal(self, task: PersonalTask, result: PersonalResult) -> None:
        try:
            if result.collection and self.personal_allowed(task):
                send_document(self.config, "personal-academics.json", {
                    "schedule": clean_schedule(result.collection.schedule),
                    "attendance": json.loads(result.collection.attendance),
                    "academic": json.loads(result.collection.performance),
                })
                emit_event("worker.owner_personal_report_sent")
        except Exception:
            emit_event("worker.owner_personal_report_failed")
