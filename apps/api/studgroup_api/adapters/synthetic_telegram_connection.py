"""Deterministic, internal-only Telegram fixture; no network implementation."""
from threading import RLock

from studgroup_api.domain.telegram_connection import Member


class SyntheticTelegram:
    def __init__(self) -> None:
        self._lock = RLock()
        self._bots: dict[int, Member] = {}
        self._members: dict[tuple[int, int], Member] = {}

    def set_bot(self, chat: int, member: Member) -> None:
        with self._lock:
            self._bots[chat] = member

    def set_member(self, chat: int, user: int, member: Member) -> None:
        with self._lock:
            self._members[chat, user] = member

    def bot(self, chat_id: int) -> Member:
        with self._lock:
            return self._bots.get(chat_id, Member("left"))

    def member(self, chat_id: int, user_id: int) -> Member:
        with self._lock:
            return self._members.get((chat_id, user_id), Member("left"))
