"""Private per-student Telegram observations. Never writes group bindings or product access."""
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from hmac import compare_digest
from secrets import token_urlsafe
from time import monotonic
from typing import Any
from uuid import UUID, uuid4

from studgroup_api.application.telegram_connection import require
from studgroup_api.application.telegram_connection_budget import check_budget
from studgroup_api.domain.telegram_connection import (
    ConnectionCode as Code,
)
from studgroup_api.domain.telegram_connection import (
    ConnectionError,
    ConnectionView,
    Issued,
    StartEvent,
)
from studgroup_api.observability import emit_event


@contextmanager
def _timed(phase: str) -> Iterator[None]:
    check_budget()
    start = monotonic()
    try:
        yield
    finally:
        emit_event(f"onboarding.{phase}", duration_ms=round((monotonic() - start) * 1000, 2))
    check_budget()


TTL = timedelta(minutes=5)


@dataclass(frozen=True)
class Owner:
    user_id: UUID
    group: UUID
    revision: int
    account: int
    actor: int
    namespace: str


@dataclass(frozen=True, repr=False)
class Observation:
    owner: Owner
    session: UUID
    attempt: UUID
    digest: bytes
    expires: datetime
    chat: int = 0
    label: str = ""
    confirmed: bool = False
    checked: datetime = datetime(1970, 1, 1, tzinfo=UTC)

    def claim(self, event: StartEvent, now: datetime) -> "Observation | None":
        if (self.chat or self.confirmed or now >= self.expires or event.actor_id != self.owner.actor
                or event.namespace != self.owner.namespace or not event.label
                or event.chat_type not in {"group", "supergroup"} or event.chat_id >= 0
                or event.anonymous or event.actor_is_bot or event.forwarded
                or not compare_digest(self.digest, sha256(event.token.encode()).digest())):
            return None
        return replace(self, chat=event.chat_id, label=event.label)

    def project(self, now: datetime) -> ConnectionView:
        if self.confirmed:
            if self.checked <= now < self.checked + TTL:
                return ConnectionView(self.owner.group, "verify", "verified", verified_at=self.checked)
            return ConnectionView(self.owner.group, "verify", "not_started", action="verify")
        if now >= self.expires:
            return ConnectionView(self.owner.group, "install", "not_started", action="install")
        if self.chat:
            return ConnectionView(self.owner.group, "install", "candidate_ready", self.attempt,
                                  self.label, self.expires, action="confirm")
        return ConnectionView(self.owner.group, "install", "awaiting_bot",
                              attempt_expires_at=self.expires, action="await_bot")


class OnboardingChat:
    def __init__(self, transact: Any, bot: Any, groups: Any, clock: Any) -> None:
        self.tx, self.bot, self.groups, self.clock = transact, bot, groups, clock

    def state(self, sid: UUID) -> ConnectionView:
        owner, row = self.tx(sid, lambda owner, row, write: (owner, row))
        binding = self.groups.binding(owner.group)
        if binding and (not row or row.chat != binding.chat_id or not row.confirmed):
            return ConnectionView(owner.group, "verify", "not_started", action="verify")
        if isinstance(row, Observation):
            return row.project(self.clock())
        return ConnectionView(owner.group, "install", "not_started", action="install")

    def issue(self, sid: UUID) -> Issued:
        with _timed("issue.ydb_read"):
            owner = self.tx(sid, lambda owner, row, write: owner)
        with _timed("issue.pg_binding"):
            require(self.groups.binding(owner.group) is None, Code.ALREADY_LINKED)
        token = token_urlsafe(32)
        now = self.clock()
        new = Observation(owner, sid, uuid4(), sha256(token.encode()).digest(), now + timedelta(minutes=10))
        def save(current: Owner, row: Observation | None, write: Any) -> None:
            require(current == owner, Code.CONTEXT)
            require(not row or not row.confirmed, Code.ALREADY_LINKED)
            require(not row or not row.chat or now >= row.expires, Code.PENDING)
            write(new)
        with _timed("issue.ydb_write"):
            self.tx(sid, save)
        with _timed("issue.local_link"):
            url = self.bot.launch_url(token)
        return Issued(new.project(now), new.expires, url)

    def cancel(self, sid: UUID) -> ConnectionView:
        self.tx(sid, lambda owner, row, write: write(None))
        return self.state(sid)

    def confirm(self, sid: UUID, candidate_id: UUID) -> ConnectionView:
        return self._check(sid, candidate_id)

    def verify(self, sid: UUID) -> ConnectionView:
        return self._check(sid, None)

    def _check(self, sid: UUID, candidate: UUID | None) -> ConnectionView:
        owner, row = self.tx(sid, lambda owner, row, write: (owner, row))
        binding = self.groups.binding(owner.group)
        now = self.clock()
        if candidate is not None:
            require(bool(row and row.attempt == candidate and row.chat and now < row.expires),
                    Code.CANDIDATE_INVALID)
            require(not binding or (row is not None and binding.chat_id == row.chat), Code.CHAT_CONFLICT)
        elif not binding:
            require(bool(row and row.confirmed), Code.CANDIDATE_INVALID)
        if binding:
            chat = binding.chat_id
        elif row and row.chat:
            chat = row.chat
        else:
            raise ConnectionError(Code.CANDIDATE_INVALID)
        with _timed("verify.telegram_bot"):
            bot = self.bot.bot(chat)
        require(bot.present, Code.BOT_MISSING)
        require(bot.bot_ready, Code.RIGHTS)
        with _timed("verify.telegram_member"):
            member = self.bot.member(chat, owner.actor)
        require(member.present, Code.NOT_MEMBER)
        require(bool(binding) or member.administrator, Code.NOT_ADMIN)
        require(self.groups.binding(owner.group) == binding, Code.CHAT_CONFLICT)
        checked = Observation(owner, sid, uuid4(), bytes(32), now, chat, confirmed=True, checked=now)
        def save(current: Owner, latest: Observation | None, write: Any) -> None:
            require(current == owner and latest == row, Code.CONTEXT)
            require(candidate is None or (latest is not None and self.clock() < latest.expires), Code.EXPIRED)
            write(checked)
        self.tx(sid, save)
        return checked.project(self.clock())
