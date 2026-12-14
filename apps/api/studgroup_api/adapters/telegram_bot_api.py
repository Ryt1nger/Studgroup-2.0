"""Read-only Bot API client. No webhook setup, polling, writes or message collection."""
import http.client
import json
import re
import ssl
from collections.abc import Mapping
from typing import Protocol
from urllib.parse import urlencode

from studgroup_api.adapters.telegram_live_config import TelegramLiveSettings
from studgroup_api.application.telegram_connection import TOKEN_PATTERN
from studgroup_api.application.telegram_connection_budget import check_budget, remaining_seconds
from studgroup_api.domain.telegram_connection import ConnectionCode, ConnectionError, Member

HOST = "api.telegram.org"
METHODS = frozenset({"getMe", "getChatMember"})
MAX_RESPONSE = 65536
STARTUP_IDENTITY_TIMEOUT = 8.0


def unavailable() -> ConnectionError:
    return ConnectionError(ConnectionCode.DEPENDENCY)


def strict_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def reject_constant(_: str) -> object:
    raise ValueError("Invalid JSON constant")


def object_value(value: object) -> dict[str, object]:
    if not isinstance(value, dict) or not all(isinstance(k, str) for k in value):
        raise unavailable()
    return dict(value)


def integer(value: object) -> int:
    if type(value) is not int:
        raise unavailable()
    return value


class Transport(Protocol):
    def post(
        self, token: str, method: str, fields: Mapping[str, int], timeout: float,
    ) -> object: ...


class HttpsBotTransport:
    """Fixed TLS host, no redirects/proxies, no retries, bounded response."""

    def post(
        self, token: str, method: str, fields: Mapping[str, int], timeout: float,
    ) -> object:
        if (
            method not in METHODS
            or not re.fullmatch(r"[1-9][0-9]{0,15}:[A-Za-z0-9_-]{20,128}", token)
            or timeout <= 0
        ):
            raise unavailable()
        connection = http.client.HTTPSConnection(
            HOST, timeout=timeout, context=ssl.create_default_context(),
        )
        try:
            # Never log this path: Telegram requires the bot token in it.
            connection.request(
                "POST", f"/bot{token}/{method}", json.dumps(dict(fields)).encode(),
                {"Content-Type": "application/json", "Accept": "application/json"},
            )
            response = connection.getresponse()
            if response.status != 200:
                raise unavailable()
            data = response.read(MAX_RESPONSE + 1)
            if len(data) > MAX_RESPONSE:
                raise unavailable()
            return json.loads(
                data, object_pairs_hook=strict_object, parse_constant=reject_constant,
            )
        except (OSError, http.client.HTTPException, ValueError, UnicodeError, RecursionError):
            # Do not expose upstream URL, response body, token, or identifiers.
            raise unavailable() from None
        finally:
            connection.close()


def parse_member(value: object, *, expected_id: int, expected_bot: bool) -> Member:
    row = object_value(value)
    user = object_value(row.get("user"))
    if integer(user.get("id")) != expected_id or user.get("is_bot") is not expected_bot:
        raise unavailable()
    status = row.get("status")
    if not isinstance(status, str):
        raise unavailable()
    is_member, can_manage = row.get("is_member", False), row.get("can_manage_chat", False)
    if type(is_member) is not bool or type(can_manage) is not bool:
        raise unavailable()
    if status == "restricted" and "is_member" not in row:
        raise unavailable()
    if status == "administrator" and "can_manage_chat" not in row:
        raise unavailable()
    member = Member(status, is_member, can_manage)
    if not member.known:
        raise unavailable()
    return member


class TelegramBotAPI:
    def __init__(self, config: TelegramLiveSettings, transport: Transport | None = None) -> None:
        if not config.test_bot_enabled:
            raise unavailable()
        self.config = config
        self.transport = transport if transport is not None else HttpsBotTransport()
        self._verified = False

    def _request(
        self, method: str, fields: Mapping[str, int], *, startup_identity: bool = False,
    ) -> object:
        check_budget()
        if startup_identity and (method != "getMe" or fields):
            raise unavailable()
        timeout = STARTUP_IDENTITY_TIMEOUT if startup_identity else remaining_seconds()
        if timeout <= 0:
            raise unavailable()
        try:
            result = object_value(self.transport.post(self.config.token(), method, fields, timeout))
        except Exception:
            # Transport exceptions may contain a token-bearing URL.
            raise unavailable() from None
        check_budget()
        if result.get("ok") is not True or "result" not in result:
            raise unavailable()
        return result["result"]

    def verify_identity(self, *, startup: bool = False) -> None:
        """Explicit startup operation, only after deployment authorization."""
        self._verified = False
        bot = object_value(self._request("getMe", {}, startup_identity=startup))
        username = bot.get("username")
        if (
            integer(bot.get("id")) != self.config.bot_id()
            or bot.get("is_bot") is not True or bot.get("can_join_groups") is not True
            or not isinstance(username, str)
            or username.lower() != self.config.username().lower()
        ):
            raise unavailable()
        self._verified = True

    def require_ready(self) -> None:
        if not self._verified:
            raise unavailable()

    def _member(self, chat_id: int, user_id: int, *, bot: bool) -> Member:
        self.require_ready()
        if type(chat_id) is not int or not -(1 << 52) < chat_id < 0:
            raise unavailable()
        if type(user_id) is not int or not 0 < user_id < (1 << 52):
            raise unavailable()
        return parse_member(
            self._request("getChatMember", {"chat_id": chat_id, "user_id": user_id}),
            expected_id=user_id, expected_bot=bot,
        )

    def bot(self, chat_id: int) -> Member:
        return self._member(chat_id, self.config.bot_id(), bot=True)

    def member(self, chat_id: int, user_id: int) -> Member:
        return self._member(chat_id, user_id, bot=False)

    def launch_url(self, token: str) -> str:
        self.require_ready()
        if not isinstance(token, str) or not TOKEN_PATTERN.fullmatch(token):
            raise unavailable()
        query = urlencode({"startgroup": token, "admin": "manage_chat"})
        return f"https://t.me/{self.config.username()}?{query}"
