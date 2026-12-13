"""Authenticated, bounded Telegram update ingress; no router or webhook registration."""
import hmac
import json
import re
from collections.abc import Callable, Sequence
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from studgroup_api.adapters.telegram_bot_api import parse_member, reject_constant, strict_object
from studgroup_api.adapters.telegram_live_config import TelegramLiveSettings
from studgroup_api.application.telegram_connection import clean_label
from studgroup_api.application.telegram_connection_budget import bounded
from studgroup_api.domain.telegram_connection import ChangeEvent, ConnectionError, StartEvent

ALLOWED_UPDATES = ("message", "my_chat_member", "chat_member")
MAX_UPDATE_BYTES = 65536
SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"


class UpdateRejected(Exception):
    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__("Telegram update rejected")


class Outcome(StrEnum):
    IGNORED = "ignored"
    CANDIDATE = "candidate"
    INVALIDATED = "invalidated"


class UpdateSink(Protocol):
    def start(self, event: StartEvent) -> bool: ...
    def changed(self, event: ChangeEvent) -> None: ...


def record(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise UpdateRejected(400)
    return dict(value)


def identifier(value: object, low: int, high: int) -> int:
    if type(value) is not int or not low <= value < high:
        raise UpdateRejected(400)
    return value


def chat(value: object) -> tuple[int, str] | None:
    data = record(value)
    kind = data.get("type")
    if kind not in ("group", "supergroup"):
        return None
    assert isinstance(kind, str)
    return identifier(data.get("id"), -(1 << 52) + 1, 0), kind


class TelegramUpdateHandler:
    def __init__(
        self, config: TelegramLiveSettings, sink: UpdateSink,
        clock: Callable[[], datetime],
    ) -> None:
        self.config = config
        self.sink = sink
        self.clock = clock

    def authenticate(self, secret_headers: Sequence[str]) -> None:
        if not self.config.test_bot_enabled:
            raise UpdateRejected(503)
        if (len(secret_headers) != 1
                or not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", secret_headers[0])
                or not hmac.compare_digest(
            secret_headers[0].encode("ascii"), self.config.secret().encode("ascii"),
        )):
            raise UpdateRejected(401)

    @bounded
    def handle(self, secret_headers: Sequence[str], body: bytes) -> Outcome:
        self.authenticate(secret_headers)
        if len(body) > MAX_UPDATE_BYTES:
            raise UpdateRejected(413)
        try:
            update = record(json.loads(
                body, object_pairs_hook=strict_object, parse_constant=reject_constant,
            ))
        except (ValueError, UnicodeError, RecursionError):
            raise UpdateRejected(400) from None
        update_id = identifier(update.get("update_id"), 0, 1 << 64)
        kinds = [kind for kind in ALLOWED_UPDATES if kind in update]
        if len(kinds) > 1:
            raise UpdateRejected(400)
        if not kinds:
            return Outcome.IGNORED
        kind = kinds[0]
        data = record(update[kind])
        target = chat(data.get("chat"))
        if target is None:
            return Outcome.IGNORED
        chat_id, chat_type = target
        if kind == "message":
            return self._message(data, update_id, chat_id, chat_type)
        return self._membership(data, kind, update_id, chat_id)

    def _message(
        self, data: dict[str, object], update_id: int, chat_id: int, chat_type: str,
    ) -> Outcome:
        # Bot administrators receive ordinary messages, too. Never retain,
        # echo, log, or process them beyond checking for the expected command.
        text = data.get("text")
        if not isinstance(text, str) or len(text) > 128:
            return Outcome.IGNORED
        match = re.fullmatch(
            r"/start@" + re.escape(self.config.username()) + r" ([A-Za-z0-9_-]{43})",
            text, flags=re.IGNORECASE | re.ASCII,
        )
        if match is None:
            return Outcome.IGNORED
        if any(key in data for key in (
            "sender_chat", "forward_origin", "forward_from", "forward_from_chat",
            "forward_date", "forward_sender_name", "via_bot", "is_automatic_forward",
        )):
            return Outcome.IGNORED
        entities = data.get("entities")
        command_length = len("/start@" + self.config.username())
        if not isinstance(entities, list) or not any(
            isinstance(entity, dict) and entity.get("type") == "bot_command"
            and type(entity.get("offset")) is int and entity["offset"] == 0
            and type(entity.get("length")) is int and entity["length"] == command_length
            for entity in entities
        ):
            return Outcome.IGNORED
        actor = record(data.get("from"))
        if actor.get("is_bot") is not False:
            return Outcome.IGNORED
        actor_id = identifier(actor.get("id"), 1, 1 << 52)
        date = identifier(data.get("date"), 0, 1 << 63)
        age = self.clock().timestamp() - date
        if not -30 <= age < 600:
            return Outcome.IGNORED
        raw_label = record(data.get("chat")).get("title")
        label = clean_label(raw_label) if isinstance(raw_label, str) else None
        if not label:
            return Outcome.IGNORED
        claimed = self.sink.start(StartEvent(
            self.config.namespace, update_id, match[1], actor_id, chat_id, chat_type, label,
        ))
        return Outcome.CANDIDATE if claimed else Outcome.IGNORED

    def _membership(
        self, data: dict[str, object], kind: str, update_id: int, chat_id: int,
    ) -> Outcome:
        # Never grant from an event. Out-of-order negative events merely
        # invalidate; a fresh getChatMember observation is required to restore.
        old = record(data.get("old_chat_member"))
        new = record(data.get("new_chat_member"))
        target = record(new.get("user"))
        user_id = identifier(target.get("id"), 1, 1 << 52)
        is_bot = target.get("is_bot")
        if type(is_bot) is not bool:
            raise UpdateRejected(400)
        if kind == "my_chat_member" and (user_id != self.config.bot_id() or not is_bot):
            raise UpdateRejected(400)
        if kind == "chat_member" and is_bot:
            return Outcome.IGNORED
        try:
            before = parse_member(old, expected_id=user_id, expected_bot=is_bot)
            after = parse_member(new, expected_id=user_id, expected_bot=is_bot)
        except ConnectionError:
            raise UpdateRejected(400) from None
        date = identifier(data.get("date"), 0, 1 << 63)
        if date > self.clock().timestamp() + 30:
            raise UpdateRejected(400)
        if kind == "my_chat_member":
            # Addition/promotion never supplies a start token or grants proof.
            # All changed bot capabilities fence prior observations.
            if before == after and old == new:
                return Outcome.IGNORED
            self.sink.changed(ChangeEvent(self.config.namespace, update_id, chat_id, True))
        elif not after.present:
            self.sink.changed(ChangeEvent(
                self.config.namespace, update_id, chat_id, False, user_id,
            ))
        else:
            return Outcome.IGNORED
        return Outcome.INVALIDATED
