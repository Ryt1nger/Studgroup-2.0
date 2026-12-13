"""Synthetic only. Atomic fakes model the port contracts, not actual DB behavior."""
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Barrier, RLock
from typing import TypeVar
from uuid import UUID, uuid4

import pytest

from studgroup_api.application.telegram_connection import (
    TelegramConnectionService,
    require,
)
from studgroup_api.domain.telegram_connection import (
    Attempt,
    AttemptPhase,
    Binding,
    ChangeEvent,
    ConnectionCode,
    ConnectionError,
    EventReceipt,
    Evidence,
    Installation,
    Member,
    PendingChange,
    Selection,
    StartEvent,
    StartReceipt,
)

T = TypeVar("T")
CHAT = -100000000001
OTHER_CHAT = -100000000002


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 13, 9, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class Personal:
    def __init__(self) -> None:
        self.lock = RLock()
        self.selections: dict[UUID, Selection] = {}
        self.attempts: dict[UUID, Attempt] = {}
        self.guards: dict[UUID, UUID] = {}
        self.digests: dict[bytes, UUID] = {}
        self.members: dict[tuple[UUID, UUID], Evidence] = {}
        self.events: dict[tuple[str, int], EventReceipt] = {}
        self.starts: dict[tuple[str, int], StartReceipt] = {}
        self.pending: dict[tuple[int, UUID], PendingChange] = {}
        self.member_epochs: dict[tuple[UUID, UUID], int] = {}
        self.fail_after: str | None = None

    def run(self, fn: Callable[["Personal"], T]) -> T:
        with self.lock:
            snapshot = [d.copy() for d in (
                self.attempts, self.guards, self.digests, self.members, self.events,
                self.starts, self.pending, self.member_epochs,
            )]
            try:
                result = fn(self)
            except Exception:
                (
                    self.attempts, self.guards, self.digests, self.members, self.events,
                    self.starts, self.pending, self.member_epochs,
                ) = snapshot
                raise
            if self.fail_after == fn.__name__:
                self.fail_after = None
                raise ConnectionError(ConnectionCode.DEPENDENCY)
            return result

    def selection(self, session_id: UUID) -> Selection:
        s = self.selections.get(session_id)
        if s is None:
            raise ConnectionError(ConnectionCode.SESSION)
        return s

    def original_selection(self, session_id: UUID) -> Selection:
        return self.selection(session_id)

    def attempt(self, group_id: UUID) -> Attempt | None:
        aid = self.guards.get(group_id)
        return None if aid is None else self.attempts[aid]

    def by_digest(self, digest: bytes) -> Attempt | None:
        aid = self.digests.get(digest)
        return None if aid is None else self.attempts[aid]

    def put_attempt(self, attempt: Attempt) -> None:
        if attempt.id not in self.attempts:
            assert attempt.digest not in self.digests
            self.guards[attempt.group_id] = attempt.id
            self.digests[attempt.digest] = attempt.id
        assert self.guards[attempt.group_id] == attempt.id
        self.attempts[attempt.id] = attempt

    def evidence(self, user_id: UUID, group_id: UUID) -> Evidence | None:
        return self.members.get((user_id, group_id))

    def put_evidence(self, evidence: Evidence) -> None:
        key = (evidence.user_id, evidence.group_id)
        previous = self.members.get(key)
        if previous is None or (previous.epoch, previous.checked_at) <= (
            evidence.epoch, evidence.checked_at,
        ):
            self.members[key] = evidence

    def member_epoch(self, user_id: UUID, group_id: UUID) -> int:
        return self.member_epochs.get((user_id, group_id), 0)

    def invalidate_member(self, user_id: UUID, group_id: UUID) -> None:
        self.member_epochs[user_id, group_id] = self.member_epoch(user_id, group_id) + 1

    def resolve_member(self, telegram_id: int, group_id: UUID) -> UUID | None:
        return next((s.user_id for s in self.selections.values()
                     if s.telegram_user_id == telegram_id and s.group_id == group_id), None)

    def start_receipt(self, namespace: str, update_id: int) -> StartReceipt | None:
        return self.starts.get((namespace, update_id))

    def put_start_receipt(self, namespace: str, update_id: int, receipt: StartReceipt) -> None:
        assert self.starts.get((namespace, update_id), receipt) == receipt
        self.starts[namespace, update_id] = receipt

    def event(self, namespace: str, update_id: int) -> EventReceipt | None:
        return self.events.get((namespace, update_id))

    def put_event(self, namespace: str, update_id: int, receipt: EventReceipt) -> None:
        self.events[namespace, update_id] = receipt

    def pending_changes(self, chat_id: int) -> list[PendingChange]:
        return [v for k, v in self.pending.items() if k[0] == chat_id][:17]

    def put_pending_change(self, change: PendingChange) -> None:
        key = (change.chat_id, change.operation_id)
        assert self.pending.get(key, change) == change
        self.pending[key] = change

    def clear_pending_change(self, change: PendingChange) -> None:
        key = (change.chat_id, change.operation_id)
        assert self.pending.get(key, change) == change
        self.pending.pop(key, None)


class Groups:
    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.lock = RLock()
        self.bindings: dict[UUID, Binding] = {}
        self.epochs: dict[int, int] = {}
        self.operations: dict[UUID, tuple[int, Installation | None]] = {}
        self.rejections: dict[UUID, ConnectionCode] = {}
        self.fail_bind_before = False
        self.fail_bind_after = False
        self.fail_change_before = False
        self.fail_change_after = False
        self.bind_count = 0
        self.before_bind: Callable[[], None] | None = None

    def binding(self, group_id: UUID) -> Binding | None:
        with self.lock:
            return self.bindings.get(group_id)

    def binding_by_chat(self, chat_id: int) -> Binding | None:
        with self.lock:
            return next((b for b in self.bindings.values() if b.chat_id == chat_id), None)

    def epoch(self, chat_id: int) -> int:
        with self.lock:
            return self.epochs.get(chat_id, 0)

    def bind(
        self, group_id: UUID, chat_id: int, operation_id: UUID, epoch: int,
        valid_until: datetime, *, allow_new: bool = True,
    ) -> Binding:
        with self.lock:
            if self.before_bind:
                hook, self.before_bind = self.before_bind, None
                hook()
            if self.fail_bind_before:
                self.fail_bind_before = False
                raise ConnectionError(ConnectionCode.DEPENDENCY)
            b = self.bindings.get(group_id)
            if b is not None:
                require(b.chat_id == chat_id and b.operation_id == operation_id,
                        ConnectionCode.CHAT_CONFLICT)
                return b
            if operation_id in self.rejections:
                raise ConnectionError(self.rejections[operation_id])
            reason = None
            if not allow_new or self.clock() >= valid_until:
                reason = ConnectionCode.EXPIRED
            elif self.epoch(chat_id) != epoch or any(
                other.chat_id == chat_id or other.operation_id == operation_id
                for other in self.bindings.values()
            ):
                reason = ConnectionCode.CHAT_CONFLICT
            if reason:
                self.rejections[operation_id] = reason
                raise ConnectionError(reason)
            b = Binding(group_id, chat_id, operation_id, 1, epoch, Installation.ACTIVE)
            self.bindings[group_id] = b
            self.bind_count += 1
            if self.fail_bind_after:
                self.fail_bind_after = False
                raise ConnectionError(ConnectionCode.DEPENDENCY)
            return b

    def restore(self, binding: Binding, valid_until: datetime) -> Binding:
        with self.lock:
            require(self.bindings.get(binding.group_id) == binding, ConnectionCode.PENDING)
            require(self.clock() < valid_until, ConnectionCode.EXPIRED)
            b = replace(binding, installation=Installation.ACTIVE)
            self.bindings[b.group_id] = b
            return b

    def invalidate(
        self, chat_id: int, operation_id: UUID, installation: Installation | None,
    ) -> None:
        with self.lock:
            if self.fail_change_before:
                self.fail_change_before = False
                raise ConnectionError(ConnectionCode.DEPENDENCY)
            if operation_id in self.operations:
                assert self.operations[operation_id] == (chat_id, installation)
                return
            epoch = self.epoch(chat_id) + 1
            self.epochs[chat_id] = epoch
            for key, binding in list(self.bindings.items()):
                if binding.chat_id == chat_id:
                    self.bindings[key] = replace(
                        binding, epoch=epoch, installation=installation or binding.installation,
                    )
            self.operations[operation_id] = (chat_id, installation)
            if self.fail_change_after:
                self.fail_change_after = False
                raise ConnectionError(ConnectionCode.DEPENDENCY)


class Telegram:
    def __init__(self) -> None:
        self.bots: dict[int, Member] = {}
        self.members: dict[tuple[int, int], Member] = {}
        self.after_member: Callable[[], None] | None = None

    def bot(self, chat_id: int) -> Member:
        return self.bots.get(chat_id, Member("left"))

    def member(self, chat_id: int, user_id: int) -> Member:
        m = self.members.get((chat_id, user_id), Member("left"))
        if self.after_member:
            hook, self.after_member = self.after_member, None
            hook()
        return m


class Scenario:
    def __init__(self) -> None:
        self.clock = Clock()
        self.personal = Personal()
        self.groups = Groups(self.clock)
        self.telegram = Telegram()
        self.tokens: list[str] = []
        self.token_lock = RLock()
        self.svc = TelegramConnectionService(
            self.personal, self.groups, self.telegram, self.clock,
            synthetic_enabled=True, token_factory=self.token,
        )
        self.group = uuid4()
        self.first = self.student(self.group, 101, installer=True)
        self.later = self.student(self.group, 102)
        self.telegram.bots[CHAT] = Member("administrator", can_manage_chat=True)
        self.telegram.members[CHAT, 101] = Member("creator")
        self.telegram.members[CHAT, 102] = Member("member")

    def student(self, group: UUID, tg_id: int, *, installer: bool = False) -> Selection:
        s = Selection(
            uuid4(), uuid4(), tg_id, group, 1, self.clock() + timedelta(hours=1),
            True, installer, True, "1" * 64,
        )
        self.personal.selections[s.session_id] = s
        return s

    def token(self) -> str:
        # Valid shape, synthetic values. The production default is CSPRNG.
        with self.token_lock:
            value = str(len(self.tokens) + 1).zfill(43)
            self.tokens.append(value)
            return value

    def event(self, token: str, *, actor: int = 101, chat: int = CHAT,
              update: int = 1) -> StartEvent:
        return StartEvent("synthetic", update, token, actor, chat, "supergroup", "Demo\u202e")

    def candidate(self, student: Selection | None = None, chat: int = CHAT,
                  update: int = 1) -> UUID:
        s = student or self.first
        issued = self.svc.issue(s.session_id)
        assert issued.launch_url is None
        assert self.svc.start(self.event(
            self.tokens[-1], actor=s.telegram_user_id, chat=chat, update=update,
        ))
        view = self.svc.state(s.session_id)
        assert view.status == "candidate_ready" and view.label == "Demo"
        assert view.candidate_id is not None
        return view.candidate_id

    def link(self) -> None:
        assert self.svc.confirm(self.first.session_id, self.candidate()).status == "verified"


def error(code: ConnectionCode, fn: Callable[[], object]) -> None:
    with pytest.raises(ConnectionError) as exc:
        fn()
    assert exc.value.code == code


def test_first_then_later_without_reinstallation() -> None:
    f = Scenario()
    f.link()
    assert f.groups.bind_count == 1
    assert f.svc.state(f.later.session_id).mode == "verify"
    error(ConnectionCode.ALREADY_LINKED, lambda: f.svc.issue(f.later.session_id))
    assert f.svc.verify(f.later.session_id).status == "verified"
    assert f.groups.bind_count == 1
    assert len(f.personal.members) == 2


def test_enrollment_separate_from_saved_lk_and_gate() -> None:
    f = Scenario()
    f.personal.selections[f.first.session_id] = replace(f.first, enrollment_verified=False)
    error(ConnectionCode.GROUP_REQUIRED, lambda: f.svc.issue(f.first.session_id))
    assert not f.personal.attempts and not f.groups.bindings
    disabled = TelegramConnectionService(f.personal, f.groups, f.telegram, f.clock)
    error(ConnectionCode.DEPENDENCY, lambda: disabled.issue(f.first.session_id))


def test_enrollment_revoked_between_candidate_and_confirm() -> None:
    f = Scenario()
    cid = f.candidate()
    f.personal.selections[f.first.session_id] = replace(f.first, enrollment_verified=False)
    error(ConnectionCode.GROUP_REQUIRED, lambda: f.svc.confirm(f.first.session_id, cid))
    assert not f.groups.bindings


def test_token_expiry_cap_rotation_and_digest_only() -> None:
    f = Scenario()
    f.personal.selections[f.first.session_id] = replace(
        f.first, session_expires_at=f.clock() + timedelta(minutes=3),
    )
    issued = f.svc.issue(f.first.session_id)
    assert issued.expires_at == f.clock() + timedelta(minutes=3)
    old = f.tokens[-1]
    a = f.personal.attempt(f.group)
    assert a is not None and len(a.digest) == 32 and old not in repr(a)
    f.svc.issue(f.first.session_id)
    assert not f.svc.start(f.event(old))
    f.clock.now += timedelta(minutes=3)
    assert not f.svc.start(f.event(f.tokens[-1]))


def test_candidate_expiry_and_takeover() -> None:
    f = Scenario()
    cid = f.candidate()
    other = f.student(f.group, 103, installer=True)
    error(ConnectionCode.NOT_ENTITLED, lambda: f.svc.issue(other.session_id))
    f.clock.now += timedelta(minutes=10)
    error(ConnectionCode.EXPIRED, lambda: f.svc.confirm(f.first.session_id, cid))
    assert f.svc.issue(other.session_id).connection.status == "awaiting_bot"


def test_wrong_actor_wrong_chat_and_duplicate_start() -> None:
    f = Scenario()
    f.svc.issue(f.first.session_id)
    token = f.tokens[-1]
    assert not f.svc.start(f.event(token, actor=999))
    assert not f.svc.start(replace(f.event(token), anonymous=True))
    assert not f.svc.start(replace(f.event(token), forwarded=True))
    assert not f.svc.start(replace(f.event(token), chat_type="private"))
    assert f.svc.start(f.event(token))
    candidate = f.svc.state(f.first.session_id).candidate_id
    assert f.svc.start(f.event(token))
    assert f.svc.state(f.first.session_id).candidate_id == candidate
    assert not f.svc.start(f.event(token, chat=OTHER_CHAT, update=2))
    error(ConnectionCode.CANDIDATE_INVALID, lambda: f.svc.confirm(f.later.session_id, uuid4()))
    assert not f.groups.bindings


def test_cannot_replay_event_into_new_attempt_or_namespace() -> None:
    f = Scenario()
    f.candidate()
    f.svc.issue(f.first.session_id)
    assert not f.svc.start(f.event(f.tokens[-1], update=1))
    other = TelegramConnectionService(
        f.personal, f.groups, f.telegram, f.clock, synthetic_enabled=True, namespace="other",
    )
    assert not other.start(replace(f.event(f.tokens[-1], update=2), namespace="other"))


@pytest.mark.parametrize(("bot", "user", "code"), [
    (Member("left"), Member("creator"), ConnectionCode.BOT_MISSING),
    (Member("member"), Member("creator"), ConnectionCode.RIGHTS),
    (Member("administrator"), Member("creator"), ConnectionCode.RIGHTS),
    (Member("administrator", can_manage_chat=True), Member("member"), ConnectionCode.NOT_ADMIN),
    (Member("administrator", can_manage_chat=True), Member("left"), ConnectionCode.NOT_MEMBER),
    (Member("unknown"), Member("creator"), ConnectionCode.DEPENDENCY),
])
def test_first_confirmation_requires_rights_and_actual_admin(
    bot: Member, user: Member, code: ConnectionCode,
) -> None:
    f = Scenario()
    cid = f.candidate()
    f.telegram.bots[CHAT] = bot
    f.telegram.members[CHAT, 101] = user
    error(code, lambda: f.svc.confirm(f.first.session_id, cid))
    assert not f.groups.bindings


@pytest.mark.parametrize(("member", "allowed"), [
    (Member("creator"), True), (Member("administrator"), True),
    (Member("member"), True), (Member("restricted", is_member=True), True),
    (Member("restricted", is_member=False), False), (Member("left"), False),
    (Member("kicked"), False),
])
def test_later_member_status_matrix(member: Member, allowed: bool) -> None:
    f = Scenario()
    f.link()
    f.telegram.members[CHAT, 102] = member
    if allowed:
        assert f.svc.verify(f.later.session_id).status == "verified"
    else:
        error(ConnectionCode.NOT_MEMBER, lambda: f.svc.verify(f.later.session_id))
        assert f.personal.evidence(f.later.user_id, f.group) is None


def test_five_minute_evidence_and_negative_recheck() -> None:
    f = Scenario()
    f.link()
    f.clock.now += timedelta(minutes=5)
    assert f.svc.state(f.first.session_id).status != "verified"
    assert f.svc.verify(f.first.session_id).status == "verified"
    f.telegram.members[CHAT, 101] = Member("left")
    error(ConnectionCode.NOT_MEMBER, lambda: f.svc.verify(f.first.session_id))
    assert f.svc.state(f.first.session_id).status != "verified"


def test_bot_loss_preserves_binding_and_restores_same_chat_only() -> None:
    f = Scenario()
    f.link()
    original = f.groups.binding(f.group)
    assert original is not None
    f.telegram.bots[CHAT] = Member("left")
    event = ChangeEvent("synthetic", 100, CHAT, True)
    f.svc.changed(event)
    epoch = f.groups.epoch(CHAT)
    f.svc.changed(event)
    assert f.groups.epoch(CHAT) == epoch
    error(ConnectionCode.BOT_MISSING, lambda: f.svc.verify(f.first.session_id))
    assert f.svc.state(f.first.session_id).status == "bot_missing"
    error(ConnectionCode.ALREADY_LINKED, lambda: f.svc.issue(f.first.session_id))
    f.telegram.bots[CHAT] = Member("administrator", can_manage_chat=True)
    assert f.svc.verify(f.first.session_id).status == "verified"
    restored = f.groups.binding(f.group)
    assert restored is not None and restored.chat_id == original.chat_id
    assert restored.operation_id == original.operation_id and f.groups.bind_count == 1


@pytest.mark.parametrize("after", [False, True])
def test_event_unknown_commit_blocks_evidence_and_recovers(after: bool) -> None:
    f = Scenario()
    f.link()
    event = ChangeEvent("synthetic", 100, CHAT, False)
    f.groups.fail_change_after = after
    f.groups.fail_change_before = not after
    error(ConnectionCode.DEPENDENCY, lambda: f.svc.changed(event))
    assert f.svc.state(f.first.session_id).status == "pending"
    f.svc.changed(event)
    assert f.groups.epoch(CHAT) == 1
    assert f.svc.state(f.first.session_id).status != "verified"


def test_negative_recheck_unknown_commit_is_durably_fenced() -> None:
    f = Scenario()
    f.link()
    f.telegram.members[CHAT, 101] = Member("left")
    f.personal.fail_after = "invalidate"
    error(ConnectionCode.DEPENDENCY, lambda: f.svc.verify(f.first.session_id))
    assert f.svc.state(f.first.session_id).status != "verified"
    error(ConnectionCode.NOT_MEMBER, lambda: f.svc.verify(f.first.session_id))
    assert f.svc.state(f.first.session_id).status != "verified"


def test_delayed_positive_observation_cannot_override_new_event() -> None:
    f = Scenario()
    f.link()
    f.telegram.after_member = lambda: f.svc.changed(ChangeEvent("synthetic", 100, CHAT, True))
    error(ConnectionCode.PENDING, lambda: f.svc.verify(f.first.session_id))
    assert f.svc.state(f.first.session_id).status == "connection_lost"


@pytest.mark.parametrize("after", [False, True])
def test_pg_unknown_commit_recovers_exact_operation(after: bool) -> None:
    f = Scenario()
    cid = f.candidate()
    f.groups.fail_bind_before = not after
    f.groups.fail_bind_after = after
    error(ConnectionCode.DEPENDENCY, lambda: f.svc.confirm(f.first.session_id, cid))
    a = f.personal.attempt(f.group)
    assert a is not None and a.phase == AttemptPhase.PENDING
    error(ConnectionCode.PENDING, lambda: f.svc.issue(f.first.session_id))
    assert f.svc.verify(f.later.session_id).status == "verified"
    assert f.groups.bind_count == 1
    assert f.personal.evidence(f.first.user_id, f.group) is None
    assert f.svc.confirm(f.first.session_id, cid).status == "verified"


def test_ydb_unknown_finish_commit_reconciles_without_duplicate_binding() -> None:
    f = Scenario()
    cid = f.candidate()
    f.personal.fail_after = "finish"
    error(ConnectionCode.DEPENDENCY, lambda: f.svc.confirm(f.first.session_id, cid))
    assert f.groups.bind_count == 1
    assert f.svc.confirm(f.first.session_id, cid).status == "verified"
    assert f.groups.bind_count == 1


def test_expired_pending_attempt_resolves_committed_operation_not_new_chat() -> None:
    f = Scenario()
    cid = f.candidate()
    f.groups.fail_bind_after = True
    error(ConnectionCode.DEPENDENCY, lambda: f.svc.confirm(f.first.session_id, cid))
    f.clock.now += timedelta(minutes=11)
    assert f.svc.verify(f.later.session_id).status == "verified"
    assert f.groups.bind_count == 1


def test_uncommitted_expired_pending_attempt_releases_after_resolution() -> None:
    f = Scenario()
    cid = f.candidate()
    f.groups.fail_bind_before = True
    error(ConnectionCode.DEPENDENCY, lambda: f.svc.confirm(f.first.session_id, cid))
    f.clock.now += timedelta(minutes=11)
    error(ConnectionCode.EXPIRED, lambda: f.svc.verify(f.first.session_id))
    assert f.svc.issue(f.first.session_id).connection.status == "awaiting_bot"
    assert f.groups.bind_count == 0


def test_revocation_after_authorization_does_not_grant_membership() -> None:
    f = Scenario()
    cid = f.candidate()
    f.groups.before_bind = lambda: f.personal.selections.pop(f.first.session_id)
    error(ConnectionCode.SESSION, lambda: f.svc.confirm(f.first.session_id, cid))
    assert f.groups.bind_count == 1
    assert f.personal.evidence(f.first.user_id, f.group) is None


def test_concurrent_first_attempts_and_candidate_claims() -> None:
    f = Scenario()
    other = f.student(f.group, 103, installer=True)
    barrier = Barrier(2)
    def issue(s: Selection) -> tuple[Selection, bool]:
        barrier.wait()
        try:
            f.svc.issue(s.session_id)
            return s, True
        except ConnectionError as exc:
            assert exc.code == ConnectionCode.NOT_ENTITLED
            return s, False
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(issue, [f.first, other]))
    assert sum(success for _, success in results) == 1
    a = f.personal.attempt(f.group)
    assert a is not None
    winner = next(s for s, success in results if success)
    from hashlib import sha256
    token = next(t for t in f.tokens if sha256(t.encode()).digest() == a.digest)
    barrier = Barrier(2)
    def claim(chat: int) -> bool:
        barrier.wait()
        return f.svc.start(f.event(token, actor=winner.telegram_user_id, chat=chat,
                                   update=100 if chat == CHAT else 101))
    with ThreadPoolExecutor(max_workers=2) as pool:
        claimed = list(pool.map(claim, [CHAT, OTHER_CHAT]))
    assert sum(claimed) == 1
    assert not f.groups.bindings


def test_same_chat_cannot_bind_two_groups_concurrently() -> None:
    f = Scenario()
    other = f.student(uuid4(), 103, installer=True)
    f.telegram.members[CHAT, 103] = Member("administrator")
    first = f.candidate()
    second = f.candidate(other, update=2)
    barrier = Barrier(2)
    def confirm(pair: tuple[Selection, UUID]) -> bool:
        s, candidate = pair
        barrier.wait()
        try:
            return f.svc.confirm(s.session_id, candidate).status == "verified"
        except ConnectionError as exc:
            assert exc.code == ConnectionCode.CHAT_CONFLICT
            return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(confirm, [(f.first, first), (other, second)]))
    assert sum(results) == 1 and f.groups.bind_count == 1


def test_wrong_context_and_cancelled_token_never_link() -> None:
    f = Scenario()
    cid = f.candidate()
    other_context = replace(f.first, session_id=uuid4())
    f.personal.selections[other_context.session_id] = other_context
    error(ConnectionCode.CANDIDATE_INVALID, lambda: f.svc.confirm(other_context.session_id, cid))
    assert f.svc.state(other_context.session_id).candidate_id is None
    f.svc.cancel(f.first.session_id)
    assert not f.svc.start(f.event(f.tokens[-1], update=2))
    assert not f.groups.bindings



def test_reissue_after_unknown_token_commit_revokes_old_digest() -> None:
    f = Scenario()
    f.personal.fail_after = "write"
    error(ConnectionCode.DEPENDENCY, lambda: f.svc.issue(f.first.session_id))
    old = f.tokens[-1]
    assert f.personal.attempt(f.group) is not None
    f.svc.issue(f.first.session_id)
    assert not f.svc.start(f.event(old))
    assert f.svc.start(f.event(f.tokens[-1], update=2))


def test_pending_visible_to_other_student_even_after_pg_commit() -> None:
    f = Scenario()
    cid = f.candidate()
    f.groups.fail_bind_after = True
    error(ConnectionCode.DEPENDENCY, lambda: f.svc.confirm(f.first.session_id, cid))
    assert f.svc.state(f.later.session_id).status == "pending"
    error(ConnectionCode.PENDING, lambda: f.svc.issue(f.first.session_id))
    assert f.svc.verify(f.later.session_id).status == "verified"
    assert f.groups.bind_count == 1


def test_waiting_student_cannot_read_other_candidate() -> None:
    f = Scenario()
    f.candidate()
    view = f.svc.state(f.later.session_id)
    assert view.status == "pending" and view.mode == "verify"
    assert view.candidate_id is None and view.label is None


def test_revoked_consent_and_regrant_never_resurrect_evidence() -> None:
    f = Scenario()
    f.link()
    f.personal.selections[f.first.session_id] = replace(
        f.first, prerequisite_verified=False,
    )
    error(ConnectionCode.GROUP_REQUIRED, lambda: f.svc.state(f.first.session_id))
    f.personal.selections[f.first.session_id] = replace(
        f.first, authorization_revision="2" * 64,
    )
    assert f.svc.state(f.first.session_id).status != "verified"
    assert f.svc.verify(f.first.session_id).status == "verified"
    e = f.personal.evidence(f.first.user_id, f.group)
    assert e is not None and e.authorization_revision == "2" * 64


def test_regrant_does_not_restore_old_candidate() -> None:
    f = Scenario()
    cid = f.candidate()
    f.personal.selections[f.first.session_id] = replace(
        f.first, authorization_revision="2" * 64,
    )
    error(ConnectionCode.CANDIDATE_INVALID, lambda: f.svc.confirm(f.first.session_id, cid))
    assert not f.svc.start(f.event(f.tokens[-1], update=2))
    assert not f.groups.bindings
    f.svc.issue(f.first.session_id)
    assert f.svc.start(f.event(f.tokens[-1], update=3))


@pytest.mark.parametrize("after", [False, True])
@pytest.mark.parametrize("revoked", ["consent", "session", "revision"])
def test_recovery_after_original_authorization_ends(after: bool, revoked: str) -> None:
    f = Scenario()
    cid = f.candidate()
    f.groups.fail_bind_before = not after
    f.groups.fail_bind_after = after
    error(ConnectionCode.DEPENDENCY, lambda: f.svc.confirm(f.first.session_id, cid))
    a = f.personal.attempt(f.group)
    assert a is not None and a.operation_id is not None and a.epoch is not None
    if revoked == "consent":
        f.personal.selections[f.first.session_id] = replace(f.first, prerequisite_verified=False)
    elif revoked == "session":
        f.personal.selections[f.first.session_id] = replace(f.first, session_expires_at=f.clock())
    else:
        f.personal.selections[f.first.session_id] = replace(f.first, authorization_revision="2" * 64)
    if after:
        assert f.svc.verify(f.later.session_id).status == "verified"
        assert f.groups.bind_count == 1
    else:
        error(ConnectionCode.EXPIRED, lambda: f.svc.verify(f.later.session_id))
        assert not f.groups.bindings
        # A stale caller carrying the formerly valid authorization cannot
        # execute the same operation after the durable terminal decision.
        error(ConnectionCode.EXPIRED, lambda: f.groups.bind(
            a.group_id, CHAT, a.operation_id, a.epoch, a.expires_at,
        ))
    assert f.personal.evidence(f.first.user_id, f.group) is None


def test_consent_revocation_during_observation_prevents_record() -> None:
    f = Scenario()
    f.link()
    f.telegram.after_member = lambda: f.personal.selections.update({
        f.later.session_id: replace(f.later, prerequisite_verified=False),
    })
    error(ConnectionCode.GROUP_REQUIRED, lambda: f.svc.verify(f.later.session_id))
    assert f.personal.evidence(f.later.user_id, f.group) is None


def test_session_expiry_during_observation_prevents_record() -> None:
    f = Scenario()
    f.link()
    f.telegram.after_member = lambda: f.personal.selections.update({
        f.later.session_id: replace(f.later, session_expires_at=f.clock()),
    })
    error(ConnectionCode.SESSION, lambda: f.svc.verify(f.later.session_id))
    assert f.personal.evidence(f.later.user_id, f.group) is None


def test_request_budget_does_not_reset_after_unknown_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    from studgroup_api.application import telegram_connection_budget as budget

    f = Scenario()
    cid = f.candidate()
    clock = [0.0]
    monkeypatch.setattr(budget, "monotonic", lambda: clock[0])
    original = f.groups.bind

    def slow_bind(
        group_id: UUID, chat_id: int, operation_id: UUID, epoch: int,
        valid_until: datetime, *, allow_new: bool = True,
    ) -> Binding:
        result = original(group_id, chat_id, operation_id, epoch, valid_until, allow_new=allow_new)
        clock[0] += 8.0
        return result

    monkeypatch.setattr(f.groups, "bind", slow_bind)
    error(ConnectionCode.DEPENDENCY, lambda: f.svc.confirm(f.first.session_id, cid))
    a = f.personal.attempt(f.group)
    assert a is not None and a.phase == AttemptPhase.PENDING
    assert f.groups.bind_count == 1 and not f.personal.members
    monkeypatch.setattr(f.groups, "bind", original)
    assert f.svc.verify(f.later.session_id).status == "verified"
    assert f.groups.bind_count == 1


def test_budget_blocks_later_phases_and_caps_native_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    from studgroup_api.application import telegram_connection_budget as budget

    clock = [100.0]
    monkeypatch.setattr(budget, "monotonic", lambda: clock[0])
    calls = []
    with budget.request_budget():
        assert budget.phase_deadline() == 103.0
        clock[0] = 106.5
        with budget.request_budget():
            assert budget.phase_deadline() == 108.0
        clock[0] = 108.0
        error(ConnectionCode.DEPENDENCY, lambda: budget.phase(lambda: calls.append("called")))
    assert not calls
    with budget.request_budget():
        assert budget.phase_deadline() == 111.0



def test_reissue_racing_confirmation_cannot_bind_old_candidate() -> None:
    f = Scenario()
    cid = f.candidate()
    f.telegram.after_member = lambda: f.svc.issue(f.first.session_id)
    error(ConnectionCode.CANDIDATE_INVALID, lambda: f.svc.confirm(f.first.session_id, cid))
    assert not f.groups.bindings
    assert f.svc.start(f.event(f.tokens[-1], chat=OTHER_CHAT, update=2))
    assert f.svc.state(f.first.session_id).status == "candidate_ready"


def test_reissue_during_authorized_binding_is_blocked() -> None:
    f = Scenario()
    cid = f.candidate()
    f.groups.before_bind = lambda: error(
        ConnectionCode.PENDING, lambda: f.svc.issue(f.first.session_id),
    )
    assert f.svc.confirm(f.first.session_id, cid).status == "verified"
    assert f.groups.bind_count == 1



def test_identified_member_departure_is_addressed_and_deduplicated() -> None:
    f = Scenario()
    f.link()
    f.svc.verify(f.later.session_id)
    event = ChangeEvent("synthetic", 120, CHAT, False, f.later.telegram_user_id)
    f.svc.changed(event)
    f.svc.changed(event)
    assert f.svc.state(f.first.session_id).status == "verified"
    assert f.svc.state(f.later.session_id).status != "verified"
    assert f.personal.member_epoch(f.later.user_id, f.group) == 1
    assert f.groups.epoch(CHAT) == 0
    error(ConnectionCode.DEPENDENCY, lambda: f.svc.changed(
        replace(event, departed_telegram_id=f.first.telegram_user_id),
    ))


def test_blank_candidate_label_rejected_without_consuming_token() -> None:
    f = Scenario()
    f.svc.issue(f.first.session_id)
    e = f.event(f.tokens[-1])
    assert not f.svc.start(replace(e, label="  \u202e "))
    assert f.svc.start(e)


def test_targeted_event_fences_inflight_positive() -> None:
    f = Scenario()
    f.link()
    f.telegram.after_member = lambda: f.svc.changed(
        ChangeEvent("synthetic", 121, CHAT, False, f.later.telegram_user_id),
    )
    error(ConnectionCode.PENDING, lambda: f.svc.verify(f.later.session_id))
    assert f.svc.state(f.first.session_id).status == "verified"



def test_observation_stale_is_distinct_from_installation_expiry() -> None:
    f = Scenario()
    f.link()
    f.clock.now += timedelta(minutes=5)
    assert f.svc.state(f.first.session_id).status == "observation_stale"
    assert f.svc.state(f.first.session_id).action == "verify"

    g = Scenario()
    cid = g.candidate()
    g.groups.fail_bind_before = True
    error(ConnectionCode.DEPENDENCY, lambda: g.svc.confirm(g.first.session_id, cid))
    g.clock.now += timedelta(minutes=5)
    error(ConnectionCode.OBSERVATION_STALE, lambda: g.svc.verify(g.first.session_id))
    assert not g.groups.bindings
