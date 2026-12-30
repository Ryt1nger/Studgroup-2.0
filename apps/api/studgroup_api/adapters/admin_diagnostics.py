"""Private, opt-in staging telemetry. Never forwards raw logs or user content."""
import http.client
import json
import logging
import os
import re
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from enum import StrEnum
from queue import Full, Queue
from threading import Event, Lock, Thread
from time import monotonic, sleep
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

HOST = "api.telegram.org"
BOT_USERNAME = "stgp_bot"
LOCAL = logging.getLogger("studgroup.diagnostics.delivery")
LOCAL.propagate = True
MAX_RESPONSE = 65536


class Code(StrEnum):
    API_STARTED = "API_STARTED"
    API_STARTUP_FAILED = "API_STARTUP_FAILED"
    API_SHUTDOWN_FAILED = "API_SHUTDOWN_FAILED"
    WORKER_STARTED = "WORKER_STARTED"
    WORKER_STOPPED = "WORKER_STOPPED"
    WORKER_DISABLED = "WORKER_DISABLED"
    WORKER_DEPENDENCY_ERROR = "WORKER_DEPENDENCY_ERROR"
    PG_MIGRATION_STARTED = "PG_MIGRATION_STARTED"
    PG_MIGRATION_VERIFIED = "PG_MIGRATION_VERIFIED"
    YDB_MIGRATION_STARTED = "YDB_MIGRATION_STARTED"
    YDB_MIGRATION_VERIFIED = "YDB_MIGRATION_VERIFIED"
    TELEGRAM_BINDING_STARTED = "TELEGRAM_BINDING_STARTED"
    TELEGRAM_BINDING_SAVED = "TELEGRAM_BINDING_SAVED"
    TELEGRAM_BINDING_NOT_SAVED = "TELEGRAM_BINDING_NOT_SAVED"
    PUBLIC_SCHEDULE_QUEUED = "PUBLIC_SCHEDULE_QUEUED"
    PERSONAL_DATA_PARTIAL = "PERSONAL_DATA_PARTIAL"
    GRADE_ROWS = "GRADE_ROWS"
    ATTENDANCE_ROWS = "ATTENDANCE_ROWS"
    PLAN_ROWS = "PLAN_ROWS"
    PERSONAL_LESSONS = "PERSONAL_LESSONS"
    PUBLIC_LESSONS = "PUBLIC_LESSONS"
    LK_QUEUED = "LK_QUEUED"
    LK_CANCELLED = "LK_CANCELLED"
    LK_SESSION_RESTORED = "LK_SESSION_RESTORED"
    LK_RETRY_WAIT = "LK_RETRY_WAIT"
    LK_LEASE_LOST = "LK_LEASE_LOST"
    CAPTCHA_WAITING = "CAPTCHA_WAITING"
    CAPTCHA_CANCELLED = "CAPTCHA_CANCELLED"
    CAPTCHA_TIMEOUT = "CAPTCHA_TIMEOUT"
    JOB_TIMEOUT = "JOB_TIMEOUT"
    LK_JOB_STARTED = "LK_JOB_STARTED"
    LK_PAGE_OPEN = "LK_PAGE_OPEN"
    LK_PAGE_LOADED = "LK_PAGE_LOADED"
    LK_FORM_FOUND = "LK_FORM_FOUND"
    LK_FORM_FILLED = "LK_FORM_FILLED"
    LK_FORM_SUBMITTED = "LK_FORM_SUBMITTED"
    LK_RESPONSE_WAIT = "LK_RESPONSE_WAIT"
    LK_ACTION_REQUIRED = "LK_ACTION_REQUIRED"
    LK_ACTION_TIMEOUT = "LK_ACTION_TIMEOUT"
    LK_LOGIN_REJECTED = "LK_LOGIN_REJECTED"
    LK_SESSION_VISIBLE = "LK_SESSION_VISIBLE"
    LK_AUTH_FAILED = "LK_AUTH_FAILED"
    LK_AUTH_SUCCESS = "LK_AUTH_SUCCESS"
    LK_BROWSER_CLOSED = "LK_BROWSER_CLOSED"
    PERSONAL_DATA_RESULT_NOT_SAVED = "PERSONAL_DATA_RESULT_NOT_SAVED"
    PUBLIC_SCHEDULE_RESULT_NOT_SAVED = "PUBLIC_SCHEDULE_RESULT_NOT_SAVED"
    PERSONAL_DATA_LEASE_LOST = "PERSONAL_DATA_LEASE_LOST"
    PUBLIC_SCHEDULE_LEASE_LOST = "PUBLIC_SCHEDULE_LEASE_LOST"
    PERSONAL_DATA_PERSISTING = "PERSONAL_DATA_PERSISTING"
    PUBLIC_SCHEDULE_PERSISTING = "PUBLIC_SCHEDULE_PERSISTING"
    PERSONAL_DATA_STARTED = "PERSONAL_DATA_STARTED"
    PERSONAL_DATA_VALIDATED = "PERSONAL_DATA_VALIDATED"
    PERSONAL_DATA_SAVED = "PERSONAL_DATA_SAVED"
    PERSONAL_DATA_FAILED = "PERSONAL_DATA_FAILED"
    PERSONAL_DATA_RETRY_WAIT = "PERSONAL_DATA_RETRY_WAIT"
    PUBLIC_SCHEDULE_STARTED = "PUBLIC_SCHEDULE_STARTED"
    PUBLIC_SCHEDULE_VALIDATED = "PUBLIC_SCHEDULE_VALIDATED"
    PUBLIC_SCHEDULE_SAVED = "PUBLIC_SCHEDULE_SAVED"
    PUBLIC_SCHEDULE_FAILED = "PUBLIC_SCHEDULE_FAILED"
    PUBLIC_SCHEDULE_RETRY_WAIT = "PUBLIC_SCHEDULE_RETRY_WAIT"


SYSTEM = {
    "api.started": Code.API_STARTED,
    "api.startup_failed": Code.API_STARTUP_FAILED,
    "api.shutdown_failed": Code.API_SHUTDOWN_FAILED,
    "worker.started": Code.WORKER_STARTED,
    "worker.stopped": Code.WORKER_STOPPED,
    "worker.bootstrap_adapters_disabled": Code.WORKER_DISABLED,
    "worker.bootstrap_gate_closed": Code.WORKER_DISABLED,
    "worker.bootstrap_dependency": Code.WORKER_DEPENDENCY_ERROR,
    "staging.postgres.migration_started": Code.PG_MIGRATION_STARTED,
    "staging.postgres.migration_verified": Code.PG_MIGRATION_VERIFIED,
    "staging.ydb.migration_started": Code.YDB_MIGRATION_STARTED,
    "staging.ydb.migration_verified": Code.YDB_MIGRATION_VERIFIED,
}
ERROR_KINDS = frozenset({
    "unexpected", "configuration_error", "dependency_unavailable", "database_error",
    "ydb_overloaded", "ydb_timeout", "ydb_unauthorized", "ydb_session", "ydb_connection", "ydb_unknown",
    "captcha_expired", "captcha_cancelled", "captcha_unavailable",
    "captcha_widget_unsupported", "captcha_capture_failed",
    "group_mismatch", "incomplete_collection", "invalid_result", "authorization_changed", "lease_expired",
    "source_rejected", "credentials_rejected", "adapter_unavailable", "timeout", "runtime_error", "source_unavailable", "action_required",
})


@dataclass(frozen=True)
class Notice:
    code: Code
    run: UUID | None = None
    count: int | None = None
    duration_ms: int | None = None
    error_kind: str | None = None

    challenge: UUID | None = None

    def __post_init__(self) -> None:
        if self.challenge is not None and (self.code != Code.CAPTCHA_WAITING or not isinstance(self.challenge, UUID)):
            raise ValueError("Invalid manual challenge")
        if not isinstance(self.code, Code) or (self.run is not None and not isinstance(self.run, UUID)):
            raise ValueError("Invalid diagnostics event")
        for value in (self.count, self.duration_ms):
            if value is not None and (type(value) is not int or not 0 <= value <= 10_000_000):
                raise ValueError("Invalid diagnostics metric")
        if self.error_kind is not None and self.error_kind not in ERROR_KINDS:
            raise ValueError("Invalid diagnostics error category")

    def render(self) -> str:
        value = self.code.value
        if value == "API_STARTUP_FAILED":
            level = "🚨 CRITICAL"
        elif value.endswith(("_FAILED", "_ERROR", "_REJECTED")):
            level = "🔴 ERROR"
        elif value.endswith(("_REQUIRED", "_TIMEOUT", "_DISABLED", "_RETRY_WAIT", "_LEASE_LOST", "_NOT_SAVED")):
            level = "🟡 WARNING"
        elif value.endswith(("_VERIFIED", "_VALIDATED", "_SAVED", "_SUCCESS", "_VISIBLE")):
            level = "🟢 SUCCESS"
        elif value.endswith(("_STARTED", "_OPEN", "_LOADED")):
            level = "⚪ INFO"
        else:
            level = "🔵 PROCESS"
        parts = ["StudGroup 2.0 · staging", f"{level} | {value}"]
        if self.run is not None:
            parts.append(f"run: {self.run}")
        if self.count is not None:
            parts.append(f"count: {self.count}")
        if self.duration_ms is not None:
            parts.append(f"duration_ms: {self.duration_ms}")
        if self.error_kind is not None:
            parts.append(f"reason: {self.error_kind}")
        return "\n".join(parts)


@dataclass(frozen=True, repr=False)
class Config:
    token: str
    admin_id: int

    @classmethod
    def from_env(cls) -> "Config | None":
        if os.getenv("SG_DIAGNOSTICS_ENABLED") != "true":
            return None
        token = os.getenv("SG_TELEGRAM_BOT_TOKEN", "")
        admin = os.getenv("ADMIN_TELEGRAM_ID", "")
        if (
            os.getenv("SG_ENVIRONMENT") != "staging"
            or os.getenv("SG_TELEGRAM_BOT_USERNAME", "").lower() != BOT_USERNAME
            or not re.fullmatch(r"[1-9][0-9]{0,15}:[A-Za-z0-9_-]{20,128}", token)
            or not re.fullmatch(r"[1-9][0-9]{0,15}", admin)
            or not 0 < int(admin) < (1 << 52)
            or not 0 < int(token.split(":", 1)[0]) < (1 << 52)
        ):
            raise ValueError("Dedicated staging diagnostics configuration invalid")
        return cls(token, int(admin))


def post(config: Config, method: str, fields: dict[str, object]) -> dict[str, Any]:
    if method not in {"getMe", "sendMessage"}:
        raise RuntimeError("Unsupported diagnostic request")
    conn = http.client.HTTPSConnection(HOST, timeout=4, context=ssl.create_default_context())
    try:
        conn.request("POST", f"/bot{config.token}/{method}", json.dumps(fields).encode(),
                     {"Content-Type": "application/json", "Accept": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError("Diagnostic delivery rejected")
        body = response.read(MAX_RESPONSE + 1)
        if len(body) > MAX_RESPONSE:
            raise RuntimeError("Diagnostic response too large")
        data = json.loads(body)
        if not isinstance(data, dict) or data.get("ok") is not True:
            raise RuntimeError("Diagnostic response invalid")
        return data
    except Exception:
        raise RuntimeError("Diagnostic delivery unavailable") from None
    finally:
        conn.close()


class Publisher:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.queue: Queue[Notice] = Queue(maxsize=128)
        self.idle = Event()
        self.idle.set()
        self._verified = False
        self._lock = Lock()
        Thread(target=self._run, name="sg-private-diagnostics", daemon=True).start()

    def enqueue(self, notice: Notice) -> None:
        with self._lock:
            try:
                self.queue.put_nowait(notice)
                self.idle.clear()
            except Full:
                LOCAL.warning("diagnostics.queue_full")

    def _send(self, notice: Notice) -> None:
        if not self._verified:
            bot = post(self.config, "getMe", {}).get("result")
            if (
                not isinstance(bot, dict) or bot.get("is_bot") is not True
                or bot.get("id") != int(self.config.token.split(":", 1)[0])
                or str(bot.get("username", "")).lower() != BOT_USERNAME
            ):
                raise RuntimeError("Dedicated diagnostic bot not verified")
            self._verified = True
        fields: dict[str, object] = {"chat_id": self.config.admin_id, "text": notice.render()}
        if notice.challenge is not None:
            from studgroup_api.staging_targets import pilot_origin
            url = f"{pilot_origin()}/api/manual/{notice.challenge}"
            fields.update(protect_content=True, reply_markup={"inline_keyboard": [[
                {"text": "Пройти CAPTCHA", "web_app": {"url": url}}
            ]]})
        post(self.config, "sendMessage", fields)

    def _run(self) -> None:
        next_send = 0.0
        while True:
            notice = self.queue.get()
            try:
                sleep(max(0.0, next_send - monotonic()))
                self._send(notice)
            except Exception:
                self._verified = False
                LOCAL.warning("diagnostics.delivery_failed")
            finally:
                next_send = monotonic() + 1.0
                with self._lock:
                    self.queue.task_done()
                    if self.queue.empty():
                        self.idle.set()


_job_run: ContextVar[UUID | None] = ContextVar("diagnostic_job_run", default=None)


@contextmanager
def job_run(run: UUID) -> Iterator[None]:
    """Correlate nested adapter events without passing identity or session secrets."""
    token = _job_run.set(run)
    try:
        yield
    finally:
        _job_run.reset(token)


def current_run() -> UUID:
    return _job_run.get() or uuid4()


_publisher: Publisher | None = None
_configured = False
_config_lock = Lock()


def configure() -> None:
    global _publisher, _configured
    with _config_lock:
        if _configured:
            return
        _configured = True
        try:
            config = Config.from_env()
            if config is not None:
                _publisher = Publisher(config)
        except Exception:
            LOCAL.warning("diagnostics.configuration_error")


def public_run(group: UUID) -> UUID:
    return uuid5(NAMESPACE_URL, f"studgroup/public/{group}")


def personal_run(user: UUID, revision: int, selection: int) -> UUID:
    return uuid5(NAMESPACE_URL, f"studgroup/personal/{user}/{revision}/{selection}")


def publish(code: Code, *, run: UUID | None = None, count: int | None = None,
            challenge: UUID | None = None,
            duration_ms: int | None = None, error_kind: str | None = None) -> None:
    if _publisher is None:
        return
    try:
        _publisher.enqueue(Notice(code, run if run is not None else _job_run.get(), count, duration_ms, error_kind, challenge))
    except Exception:
        LOCAL.warning("diagnostics.invalid_event")


def publish_system(event: str, error_kind: str | None = None) -> None:
    code = SYSTEM.get(event)
    if code is not None:
        publish(code, error_kind=error_kind if error_kind in ERROR_KINDS else None)


def flush(timeout: float = 6.0) -> None:
    if _publisher is not None:
        _publisher.idle.wait(timeout)
