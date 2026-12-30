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
MESSAGES = {
    Code.API_STARTED: "Сервер запущен. Приложение готово принимать запросы.",
    Code.API_STARTUP_FAILED: "Сервер не запустился. Проверьте конфигурацию и доступность обеих баз данных.",
    Code.API_SHUTDOWN_FAILED: "Сервер завершил работу с ошибкой. Проверьте остановку процессов и соединений.",
    Code.WORKER_STARTED: "Фоновый обработчик запущен. Начинается проверка очереди заданий.",
    Code.WORKER_STOPPED: "Фоновый обработчик остановлен. Если остановка внеплановая, проверьте службу.",
    Code.WORKER_DISABLED: "Фоновая обработка отключена. Проверьте настройки допуска и подключения источников.",
    Code.WORKER_DEPENDENCY_ERROR: "Обработчик потерял доступ к сервису. Проверьте соединение и очередь заданий.",
    Code.PG_MIGRATION_STARTED: "Обновление PostgreSQL началось. Сервер готовит таблицы общих данных.",
    Code.PG_MIGRATION_VERIFIED: "Проверка PostgreSQL пройдена. Схема общих данных соответствует версии приложения.",
    Code.YDB_MIGRATION_STARTED: "Обновление YDB началось. Сервер готовит таблицы регистрации и личных данных.",
    Code.YDB_MIGRATION_VERIFIED: "Проверка YDB пройдена. Схема пользовательских данных соответствует версии приложения.",
    Code.TELEGRAM_BINDING_STARTED: "Подключение чата началось. Сервер проверяет выбранный чат и права участников.",
    Code.TELEGRAM_BINDING_SAVED: "Чат подключён. Сервер сохранил привязку к учебной группе.",
    Code.TELEGRAM_BINDING_NOT_SAVED: "Привязка чата не подтверждена. Проверьте права бота и результат следующей проверки.",
    Code.PUBLIC_SCHEDULE_QUEUED: "Расписание поставлено в очередь. Обработчик получит занятия группы с сайта РАНХиГС.",
    Code.PERSONAL_DATA_PARTIAL: "Из личного кабинета получены не все данные. Проверьте доступность разделов и следующий результат сбора.",
    Code.GRADE_ROWS: "Успеваемость прочитана. Подсчитаны записи с оценками.",
    Code.ATTENDANCE_ROWS: "Посещаемость прочитана. Подсчитаны отметки о посещении занятий.",
    Code.PLAN_ROWS: "Учебный план прочитан. Подсчитаны строки учебного плана.",
    Code.PERSONAL_LESSONS: "Личное расписание прочитано. Подсчитаны занятия из личного кабинета.",
    Code.PUBLIC_LESSONS: "Общее расписание прочитано. Подсчитаны занятия с открытого сайта.",
    Code.LK_QUEUED: "Вход в личный кабинет поставлен в очередь. Задание ожидает свободного обработчика.",
    Code.LK_CANCELLED: "Проверка входа отменена. Проверьте актуальность согласий и задания.",
    Code.LK_SESSION_RESTORED: "Сеанс личного кабинета восстановлен. Обработчик продолжает работу без повторного входа.",
    Code.LK_RETRY_WAIT: "Вход отложен. Обработчик повторит попытку автоматически.",
    Code.LK_LEASE_LOST: "Обработчик потерял право на задание входа. Проверьте очередь и время обработки.",
    Code.CAPTCHA_WAITING: "Нужно пройти CAPTCHA. Нажмите кнопку под сообщением и дождитесь подтверждения сайта.",
    Code.CAPTCHA_CANCELLED: "Прохождение CAPTCHA отменено. Дождитесь нового запроса перед повтором.",
    Code.CAPTCHA_TIMEOUT: "Время на CAPTCHA истекло. Пройдите проверку по новой кнопке при следующей попытке.",
    Code.JOB_TIMEOUT: "Задание не уложилось в отведённое время. Проверьте скорость источника и очередь.",
    Code.LK_JOB_STARTED: "Вход в личный кабинет начат. Обработчик получил задание на проверку входа в РАНХиГС.",
    Code.LK_PAGE_OPEN: "Открываем страницу РАНХиГС. Обработчик запрашивает страницу входа.",
    Code.LK_PAGE_LOADED: "Страница РАНХиГС загружена. Обработчик ищет форму входа.",
    Code.LK_FORM_FOUND: "Форма входа найдена. Поля доступны для заполнения.",
    Code.LK_FORM_FILLED: "Форма входа заполнена. Обработчик готовит отправку на сайт РАНХиГС.",
    Code.LK_FORM_SUBMITTED: "Форма входа отправлена. Сайт РАНХиГС проверяет данные.",
    Code.LK_RESPONSE_WAIT: "Ожидаем ответ РАНХиГС. Сайт ещё не подтвердил вход.",
    Code.LK_ACTION_REQUIRED: "Для входа нужен дополнительный шаг. Проверьте уведомление о ручной проверке.",
    Code.LK_ACTION_TIMEOUT: "Время на подтверждение входа истекло. Проверьте следующий запрос на ручное подтверждение.",
    Code.LK_LOGIN_REJECTED: "РАНХиГС отклонил вход. Пользователю нужно проверить логин и пароль на третьем шаге.",
    Code.LK_SESSION_VISIBLE: "Личный кабинет открылся. Обработчик проверяет признаки успешного входа.",
    Code.LK_AUTH_FAILED: "Вход в личный кабинет не подтверждён. Проверьте причину и последний завершённый этап.",
    Code.LK_AUTH_SUCCESS: "Вход в личный кабинет подтверждён. РАНХиГС предоставил доступ к кабинету.",
    Code.LK_BROWSER_CLOSED: "Браузер закрыт. Обработчик освободил ресурсы после попытки входа.",
    Code.PERSONAL_DATA_RESULT_NOT_SAVED: "Сохранение личных данных не подтверждено. Проверьте версию задания и доступность YDB.",
    Code.PUBLIC_SCHEDULE_RESULT_NOT_SAVED: "Сохранение общего расписания не подтверждено. Проверьте версию задания и PostgreSQL.",
    Code.PERSONAL_DATA_LEASE_LOST: "Задание по личным данным устарело. Проверьте очередь и срок выполнения в YDB.",
    Code.PUBLIC_SCHEDULE_LEASE_LOST: "Задание по общему расписанию устарело. Проверьте очередь и срок выполнения в PostgreSQL.",
    Code.PERSONAL_DATA_PERSISTING: "Сохраняем личные данные. Обработчик записывает результат в YDB.",
    Code.PUBLIC_SCHEDULE_PERSISTING: "Сохраняем общее расписание. Обработчик записывает занятия в PostgreSQL.",
    Code.PERSONAL_DATA_STARTED: "Сбор личных данных начат. Обработчик запрашивает учебные разделы личного кабинета.",
    Code.PERSONAL_DATA_VALIDATED: "Личные данные проверены. Полученный результат прошёл проверку перед записью.",
    Code.PERSONAL_DATA_SAVED: "Личные данные сохранены. YDB подтвердила запись результата.",
    Code.PERSONAL_DATA_FAILED: "Сбор личных данных остановлен. Проверьте причину и доступность личного кабинета.",
    Code.PERSONAL_DATA_RETRY_WAIT: "Сбор личных данных отложен. Очередь назначила повторную попытку.",
    Code.PUBLIC_SCHEDULE_STARTED: "Сбор общего расписания начат. Обработчик ищет занятия группы на сайте РАНХиГС.",
    Code.PUBLIC_SCHEDULE_VALIDATED: "Общее расписание проверено. Занятия подготовлены к записи.",
    Code.PUBLIC_SCHEDULE_SAVED: "Общее расписание сохранено. PostgreSQL подтвердила запись занятий.",
    Code.PUBLIC_SCHEDULE_FAILED: "Сбор общего расписания остановлен. Проверьте код группы и доступность сайта.",
    Code.PUBLIC_SCHEDULE_RETRY_WAIT: "Сбор общего расписания отложен. Очередь назначила повторную попытку.",
}

REASONS = {
    "unexpected": "Непредвиденная ошибка. Проверьте журнал по времени события.",
    "configuration_error": "Ошибка настройки. Проверьте обязательные параметры запуска.",
    "dependency_unavailable": "Зависимый сервис недоступен. Проверьте его состояние и сеть.",
    "database_error": "Ошибка базы данных. Проверьте соединение и соответствие схемы.",
    "ydb_overloaded": "YDB перегружена. Проверьте очередь запросов и доступные ресурсы.",
    "ydb_timeout": "YDB не ответила вовремя. Проверьте задержки и результат записи перед повтором.",
    "ydb_unauthorized": "YDB отклонила доступ. Проверьте права служебной учётной записи.",
    "ydb_session": "Сеанс YDB прерван. Проверьте пул соединений.",
    "ydb_connection": "Нет соединения с YDB. Проверьте сеть и доступность базы.",
    "ydb_unknown": "YDB не подтвердила результат. Проверьте журнал и состояние записи.",
    "captcha_expired": "Срок CAPTCHA истёк. Дождитесь новой кнопки.",
    "captcha_cancelled": "Проверка CAPTCHA отменена. Проверьте актуальность задания.",
    "captcha_unavailable": "Проверка CAPTCHA недоступна. Проверьте доступность страницы.",
    "captcha_widget_unsupported": "Формат CAPTCHA изменился. Проверьте совместимость формы.",
    "captcha_capture_failed": "Не удалось показать CAPTCHA. Проверьте загрузку формы в браузере.",
    "group_mismatch": "Группа не совпадает. Сверьте официальный код в личном кабинете.",
    "incomplete_collection": "Данные получены частично. Проверьте недоступные разделы.",
    "invalid_result": "Ответ не прошёл проверку. Сверьте формат источника.",
    "authorization_changed": "Условия доступа изменились. Проверьте действующие согласия и группу.",
    "lease_expired": "Истёк срок обработки. Проверьте очередь и работу обработчика.",
    "lk_session_expired": "Учебный раздел запросил повторный вход в ЛК.",
    "lk_session_missing": "Не удалось восстановить сохранённый сеанс ЛК.",
    "lk_context_rejected": "Сбор остановлен: страница или действие не разрешены для чтения.",
    "source_rejected": "Источник отклонил запрос. Проверьте условия доступа.",
    "credentials_rejected": "РАНХиГС отклонил реквизиты. Пользователю нужно повторить ввод.",
    "adapter_unavailable": "Модуль подключения недоступен. Проверьте запуск обработчика.",
    "timeout": "Превышено время ожидания. Проверьте задержку ответа сервиса.",
    "runtime_error": "Ошибка выполнения. Проверьте журнал приложения.",
    "source_unavailable": "Источник недоступен. Проверьте соединение с сайтом.",
    "action_required": "Сайт запросил ручное подтверждение. Следуйте инструкции в уведомлении.",
}
ERROR_KINDS = frozenset(REASONS)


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

    def render(self, *, technical_level: bool = True) -> str:
        value = self.code.value
        if value == "API_STARTUP_FAILED":
            icon = "🚨"
        elif value.endswith(("_FAILED", "_ERROR", "_REJECTED")):
            icon = "🔴"
        elif value.endswith(("_REQUIRED", "_TIMEOUT", "_DISABLED", "_RETRY_WAIT",
                             "_LEASE_LOST", "_NOT_SAVED", "_CANCELLED", "_PARTIAL", "_WAITING")):
            icon = "🟡"
        elif value.endswith(("_VERIFIED", "_VALIDATED", "_SAVED", "_SUCCESS", "_VISIBLE", "_RESTORED")):
            icon = "🟢"
        else:
            icon = "🔵"
        title, detail = MESSAGES[self.code].split(". ", 1)
        parts = [f"{icon} {title}", detail]
        if self.error_kind is not None:
            parts.append(REASONS[self.error_kind])
        if self.count is not None:
            label = "Записей" if value.endswith(("_ROWS", "_LESSONS")) else "Попытка"
            parts.append(f"{label} — {self.count}")
        if self.duration_ms is not None:
            parts.append(f"Время обработки — {self.duration_ms} мс")
        if self.run is not None:
            marker = "WARNING · " if technical_level and icon == "🟡" else ""
            parts.append(f"Запуск · {marker}{self.run}")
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
        fields: dict[str, object] = {"chat_id": self.config.admin_id, "text": notice.render(technical_level=False), "protect_content": True}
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
