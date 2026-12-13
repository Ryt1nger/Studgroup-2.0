"""Connection orchestration. Adapters must implement documented atomic ports."""
import hashlib
import re
import secrets
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Protocol, TypeVar
from unicodedata import category
from uuid import UUID, uuid4

from studgroup_api.application.telegram_connection_budget import bounded, phase
from studgroup_api.domain.telegram_connection import (
    Attempt,
    AttemptPhase,
    Binding,
    ChangeEvent,
    ConnectionCode,
    ConnectionError,
    ConnectionView,
    EventReceipt,
    Evidence,
    Installation,
    Issued,
    Member,
    PendingChange,
    Selection,
    StartEvent,
    StartReceipt,
)

T = TypeVar("T")
TOKEN_TTL = timedelta(minutes=10)
EVIDENCE_TTL = timedelta(minutes=5)
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
AUTHORIZATION_PATTERN = re.compile(r"[0-9a-f]{64}")
ACTIVE = frozenset({AttemptPhase.ISSUED, AttemptPhase.CANDIDATE, AttemptPhase.PENDING})


class PersonalTransaction(Protocol):
    """Single serializable YDB transaction; selection/auth is read in this transaction."""

    def selection(self, session_id: UUID) -> Selection: ...
    def original_selection(self, session_id: UUID) -> Selection: ...
    def attempt(self, group_id: UUID) -> Attempt | None: ...
    def by_digest(self, digest: bytes) -> Attempt | None: ...
    def put_attempt(self, attempt: Attempt) -> None: ...
    def evidence(self, user_id: UUID, group_id: UUID) -> Evidence | None: ...
    def put_evidence(self, evidence: Evidence) -> None: ...
    def member_epoch(self, user_id: UUID, group_id: UUID) -> int: ...
    def invalidate_member(self, user_id: UUID, group_id: UUID) -> None: ...
    def resolve_member(self, telegram_id: int, group_id: UUID) -> UUID | None: ...
    def start_receipt(self, namespace: str, update_id: int) -> StartReceipt | None: ...
    def put_start_receipt(self, namespace: str, update_id: int, receipt: StartReceipt) -> None: ...
    def pending_changes(self, chat_id: int) -> list[PendingChange]: ...
    def put_pending_change(self, change: PendingChange) -> None: ...
    def clear_pending_change(self, change: PendingChange) -> None: ...
    def event(self, namespace: str, update_id: int) -> EventReceipt | None: ...
    def put_event(self, namespace: str, update_id: int, receipt: EventReceipt) -> None: ...


class PersonalStore(Protocol):
    def run(self, fn: Callable[[PersonalTransaction], T]) -> T: ...


class GroupStore(Protocol):
    """PG calls commit before returning, never receive personal identifiers.

    bind must lock the academic group and chat epoch, enforce both unique keys,
    recognize the exact operation first (even if stale), then check epoch and
    deadline for a new binding. A confirmed terminal conflict means no write.
    invalidate deduplicates opaque operation IDs atomically with epoch bump.
    restore checks the same immutable binding, epoch and deadline atomically.
    """

    def binding(self, group_id: UUID) -> Binding | None: ...
    def binding_by_chat(self, chat_id: int) -> Binding | None: ...
    def epoch(self, chat_id: int) -> int: ...
    def bind(
        self, group_id: UUID, chat_id: int, operation_id: UUID, epoch: int,
        valid_until: datetime, *, allow_new: bool = True,
    ) -> Binding: ...
    def restore(
        self, binding: Binding, valid_until: datetime,
    ) -> Binding: ...
    def invalidate(
        self, chat_id: int, operation_id: UUID, installation: Installation | None,
    ) -> None: ...


class TelegramPort(Protocol):
    """Trusted membership observation port; no raw messages."""

    def bot(self, chat_id: int) -> Member: ...
    def member(self, chat_id: int, user_id: int) -> Member: ...


def require(condition: bool, code: ConnectionCode) -> None:
    if not condition:
        raise ConnectionError(code)


def digest_token(token: str) -> bytes:
    return hashlib.sha256(token.encode("ascii")).digest()


def same_selection(a: Selection, b: Selection) -> bool:
    return (
        a.user_id == b.user_id and a.telegram_user_id == b.telegram_user_id
        and a.group_id == b.group_id and a.revision == b.revision
        and a.authorization_revision == b.authorization_revision
    )


def same_owner(a: Attempt, s: Selection) -> bool:
    return a.user_id == s.user_id and a.group_id == s.group_id and a.selection_revision == s.revision


def owns(a: Attempt, s: Selection) -> bool:
    return same_owner(a, s) and a.authorization_revision == s.authorization_revision


def clean_label(label: str | None) -> str | None:
    if label is None:
        return None
    return " ".join("".join(c for c in label if not category(c).startswith("C")).split())[:128].strip() or None


class TelegramConnectionService:
    def __init__(
        self, personal: PersonalStore, groups: GroupStore, telegram: TelegramPort,
        clock: Callable[[], datetime], *, synthetic_enabled: bool = False,
        namespace: str = "synthetic", token_factory: Callable[[], str] | None = None,
        live_enabled: bool = False, launch_url: Callable[[str], str] | None = None,
    ) -> None:
        self.personal = personal
        self.groups = groups
        self.telegram = telegram
        self.clock = clock
        if live_enabled and (synthetic_enabled or launch_url is None or not namespace.startswith("telegram:")):
            raise ConnectionError(ConnectionCode.DEPENDENCY)
        if not live_enabled and launch_url is not None:
            raise ConnectionError(ConnectionCode.DEPENDENCY)
        self.enabled = synthetic_enabled or live_enabled
        self.live_enabled = live_enabled
        self.launch_url = launch_url
        self.namespace = namespace
        self.token_factory = token_factory or (lambda: secrets.token_urlsafe(32))

    def _gate(self) -> None:
        require(self.enabled and bool(self.namespace), ConnectionCode.DEPENDENCY)

    def _selection(self, tx: PersonalTransaction, session_id: UUID) -> Selection:
        self._gate()
        return self._validate_selection(tx.selection(session_id), session_id)

    def _validate_selection(self, s: Selection, session_id: UUID) -> Selection:
        require(s.session_id == session_id, ConnectionCode.CONTEXT)
        require(self.clock() < s.session_expires_at, ConnectionCode.SESSION)
        require(s.revision > 0 and 0 < s.telegram_user_id < (1 << 52), ConnectionCode.DEPENDENCY)
        require(s.enrollment_verified and s.prerequisite_verified, ConnectionCode.GROUP_REQUIRED)
        require(bool(AUTHORIZATION_PATTERN.fullmatch(s.authorization_revision)),
                ConnectionCode.DEPENDENCY)
        return s

    def _current(self, tx: PersonalTransaction, selection: Selection) -> Selection:
        s = self._selection(tx, selection.session_id)
        require(same_selection(s, selection), ConnectionCode.GROUP_REQUIRED)
        return s

    def _get(self, session_id: UUID) -> Selection:
        return phase(self.personal.run, lambda tx: self._selection(tx, session_id))

    def _scope(self, attempt: Attempt | None, binding: Binding | None = None) -> None:
        # Shared PG bindings have no bot identifier; the durable YDB attempt
        # supplies the origin. Do not adopt a synthetic or other bot binding.
        if not self.live_enabled:
            return
        if attempt is not None:
            require(attempt.namespace == self.namespace, ConnectionCode.DEPENDENCY)
        if binding is not None:
            require(attempt is not None and attempt.operation_id == binding.operation_id
                    and attempt.chat_id == binding.chat_id
                    and attempt.phase in {AttemptPhase.DONE, AttemptPhase.PENDING},
                    ConnectionCode.DEPENDENCY)

    @bounded
    def state(self, session_id: UUID) -> ConnectionView:
        s = self._get(session_id)
        binding = phase(self.groups.binding, s.group_id)
        def read(tx: PersonalTransaction) -> ConnectionView:
            self._current(tx, s)
            a = tx.attempt(s.group_id)
            self._scope(a, binding)
            e = tx.evidence(s.user_id, s.group_id)
            if a and a.phase == AttemptPhase.PENDING:
                own = owns(a, s) and a.session_id == session_id
                return ConnectionView(
                    s.group_id, "install" if own else "verify", "pending",
                    action="recover" if own else "wait_for_installer",
                )
            if binding:
                verified = (
                    e is not None and e.selection_revision == s.revision
                    and e.authorization_revision == s.authorization_revision
                    and e.binding_revision == binding.revision and e.epoch == binding.epoch
                    and e.member_epoch == tx.member_epoch(s.user_id, s.group_id)
                    and self.clock() < e.expires_at and binding.installation == Installation.ACTIVE
                    and not tx.pending_changes(binding.chat_id)
                )
                if tx.pending_changes(binding.chat_id):
                    return ConnectionView(s.group_id, "verify", "pending", action="verify")
                status = "verified" if verified else {
                    Installation.ACTIVE: "not_started",
                    Installation.REMOVED: "bot_missing",
                    Installation.INSUFFICIENT: "insufficient_permissions",
                    Installation.LOST: "connection_lost",
                }[binding.installation]
                if status == "not_started" and e is not None and self.clock() >= e.expires_at:
                    status = "observation_stale"
                return ConnectionView(
                    s.group_id, "verify", status,
                    verified_at=e.checked_at if verified and e else None,
                    action="none" if verified else "verify",
                )
            if a and a.namespace == self.namespace and owns(a, s) and a.session_id == session_id:
                if a.phase in ACTIVE:
                    if self.clock() >= a.expires_at:
                        return ConnectionView(s.group_id, "install", "expired", action="install")
                    status = "candidate_ready" if a.phase == AttemptPhase.CANDIDATE else "awaiting_bot"
                    return ConnectionView(
                        s.group_id, "install", status, a.candidate_id, a.label, a.expires_at,
                        action="confirm" if a.phase == AttemptPhase.CANDIDATE else "await_bot",
                    )
            if a and a.phase in ACTIVE and self.clock() < a.expires_at:
                return ConnectionView(s.group_id, "verify", "pending", action="wait_for_installer")
            return ConnectionView(
                s.group_id, "install" if s.installer_entitled else "verify", "not_started",
                action="install" if s.installer_entitled else "wait_for_installer",
            )
        # Read-only result, never authorization. Re-read shared snapshot to
        # reject a concurrently invalidated positive observation.
        result = phase(self.personal.run, read)
        if result.status == "verified":
            if phase(self.groups.binding, s.group_id) != binding:
                raise ConnectionError(ConnectionCode.PENDING)
            def final_check(tx: PersonalTransaction) -> None:
                self._current(tx, s)
                e = tx.evidence(s.user_id, s.group_id)
                require(binding is not None and e is not None
                        and e.authorization_revision == s.authorization_revision
                        and e.selection_revision == s.revision
                        and e.binding_revision == binding.revision and e.epoch == binding.epoch
                        and e.member_epoch == tx.member_epoch(s.user_id, s.group_id)
                        and self.clock() < e.expires_at
                        and not tx.pending_changes(binding.chat_id), ConnectionCode.PENDING)
            phase(self.personal.run, final_check)
        return result

    @bounded
    def issue(self, session_id: UUID) -> Issued:
        s = self._get(session_id)
        def check_guard(tx: PersonalTransaction) -> None:
            self._current(tx, s)
            old = tx.attempt(s.group_id)
            self._scope(old)
            require(old is None or old.phase != AttemptPhase.PENDING, ConnectionCode.PENDING)
        phase(self.personal.run, check_guard)
        require(phase(self.groups.binding, s.group_id) is None, ConnectionCode.ALREADY_LINKED)
        require(s.installer_entitled, ConnectionCode.NOT_ENTITLED)
        token = self.token_factory()
        require(bool(TOKEN_PATTERN.fullmatch(token)), ConnectionCode.DEPENDENCY)
        digest = digest_token(token)
        launch_url = self.launch_url(token) if self.launch_url is not None else None
        def write(tx: PersonalTransaction) -> Attempt:
            current = self._current(tx, s)
            require(current.installer_entitled, ConnectionCode.NOT_ENTITLED)
            now = self.clock()
            old = tx.attempt(s.group_id)
            self._scope(old)
            if old and old.phase == AttemptPhase.PENDING:
                raise ConnectionError(ConnectionCode.PENDING)
            if old and old.phase == AttemptPhase.DONE:
                raise ConnectionError(ConnectionCode.ALREADY_LINKED)
            if old and old.phase in ACTIVE and now < old.expires_at:
                require(old.namespace == self.namespace, ConnectionCode.NOT_ENTITLED)
                require(same_owner(old, s), ConnectionCode.NOT_ENTITLED)
                require(old.session_id == session_id, ConnectionCode.NOT_ENTITLED)
            require(tx.by_digest(digest) is None, ConnectionCode.DEPENDENCY)
            if old and old.phase in ACTIVE:
                tx.put_attempt(replace(old, phase=AttemptPhase.CANCELLED))
            new = Attempt(
                uuid4(), current.user_id, session_id, current.group_id, current.revision,
                current.authorization_revision, self.namespace, digest,
                min(now + TOKEN_TTL, current.session_expires_at),
            )
            tx.put_attempt(new)
            return new
        a = phase(self.personal.run, write)
        # Link returned only after the digest transaction commits. No raw
        # token is persisted or recoverable; retry rotates an unclaimed attempt.
        return Issued(
            ConnectionView(s.group_id, "install", "awaiting_bot", attempt_expires_at=a.expires_at,
                           action="await_bot"),
            a.expires_at, launch_url,
        )

    @bounded
    def start(self, event: StartEvent) -> bool:
        self._gate()
        if (
            event.namespace != self.namespace or type(event.update_id) is not int
            or not 0 <= event.update_id < (1 << 64)
            or event.chat_type not in {"group", "supergroup"} or type(event.chat_id) is not int
            or not -(1 << 52) < event.chat_id < 0 or type(event.actor_id) is not int
            or not 0 < event.actor_id < (1 << 52)
            or event.anonymous or event.forwarded or event.actor_is_bot
            or not isinstance(event.token, str) or not TOKEN_PATTERN.fullmatch(event.token)
            or not isinstance(event.label, str) or clean_label(event.label) is None
        ):
            return False
        digest = digest_token(event.token)
        def claim(tx: PersonalTransaction) -> bool:
            a = tx.by_digest(digest)
            if (a is None or a.namespace != self.namespace or tx.attempt(a.group_id) != a
                    or self.clock() >= a.expires_at):
                return False
            try:
                current = self._selection(tx, a.session_id)
            except ConnectionError as exc:
                if exc.code in {
                    ConnectionCode.SESSION, ConnectionCode.CONTEXT, ConnectionCode.GROUP_REQUIRED,
                    ConnectionCode.LK_REQUIRED, ConnectionCode.ENROLLMENT_REQUIRED,
                    ConnectionCode.CONSENTS_REQUIRED,
                }:
                    return False
                raise
            if not (
                current.installer_entitled and owns(a, current)
                and current.telegram_user_id == event.actor_id
            ):
                return False
            if tx.event(event.namespace, event.update_id) is not None:
                return False
            receipt = tx.start_receipt(event.namespace, event.update_id)
            if receipt is not None:
                return (
                    receipt.attempt_id == a.id and receipt.chat_id == event.chat_id
                    and a.phase == AttemptPhase.CANDIDATE
                )
            if a.phase not in {AttemptPhase.ISSUED, AttemptPhase.CANDIDATE}:
                return False
            if a.phase == AttemptPhase.CANDIDATE and a.chat_id != event.chat_id:
                return False
            if a.phase == AttemptPhase.ISSUED:
                tx.put_attempt(replace(
                    a, phase=AttemptPhase.CANDIDATE, candidate_id=uuid4(),
                    chat_id=event.chat_id, label=clean_label(event.label),
                ))
            tx.put_start_receipt(
                event.namespace, event.update_id, StartReceipt(a.id, event.chat_id),
            )
            return True
        return phase(self.personal.run, claim)

    @bounded
    def cancel(self, session_id: UUID) -> ConnectionView:
        s = self._get(session_id)
        def write(tx: PersonalTransaction) -> None:
            self._current(tx, s)
            a = tx.attempt(s.group_id)
            if a and same_owner(a, s):
                require(a.phase != AttemptPhase.PENDING, ConnectionCode.PENDING)
                if a.phase in ACTIVE and a.session_id == session_id and a.namespace == self.namespace:
                    tx.put_attempt(replace(a, phase=AttemptPhase.CANCELLED))
        phase(self.personal.run, write)
        return self.state(session_id)

    def _check(self, chat_id: int, user_id: int, *, installer: bool) -> None:
        bot = phase(self.telegram.bot, chat_id)
        require(bot.known, ConnectionCode.DEPENDENCY)
        require(bot.present, ConnectionCode.BOT_MISSING)
        require(bot.bot_ready, ConnectionCode.RIGHTS)
        member = phase(self.telegram.member, chat_id, user_id)
        require(member.known, ConnectionCode.DEPENDENCY)
        require(member.present, ConnectionCode.NOT_MEMBER)
        if installer:
            require(member.administrator, ConnectionCode.NOT_ADMIN)

    @bounded
    def confirm(self, session_id: UUID, candidate_id: UUID) -> ConnectionView:
        s = self._get(session_id)
        def read(tx: PersonalTransaction) -> Attempt:
            current = self._current(tx, s)
            a = tx.attempt(s.group_id)
            if (not a or a.namespace != self.namespace or not owns(a, current)
                    or a.candidate_id != candidate_id):
                raise ConnectionError(ConnectionCode.CANDIDATE_INVALID)
            require(a.session_id == session_id, ConnectionCode.CANDIDATE_INVALID)
            if a.phase in {AttemptPhase.DONE, AttemptPhase.PENDING}:
                return a
            require(current.installer_entitled, ConnectionCode.NOT_ENTITLED)
            require(self.clock() < a.expires_at, ConnectionCode.EXPIRED)
            require(a.phase == AttemptPhase.CANDIDATE and bool(a.label)
                    and clean_label(a.label) == a.label, ConnectionCode.CANDIDATE_INVALID)
            return a
        a = phase(self.personal.run, read)
        if a.phase == AttemptPhase.DONE:
            return self.verify(session_id)
        if a.chat_id is None:
            raise ConnectionError(ConnectionCode.CANDIDATE_INVALID)
        fresh_operation: UUID | None = None
        if a.phase != AttemptPhase.PENDING:
            self._drain_changes(a.chat_id)
            epoch = phase(self.groups.epoch, a.chat_id)
            observed_at = self.clock()
            self._check(a.chat_id, s.telegram_user_id, installer=True)
            operation_id = uuid4()
            def authorize(tx: PersonalTransaction) -> Attempt:
                current = self._current(tx, s)
                require(current.installer_entitled, ConnectionCode.NOT_ENTITLED)
                old = tx.attempt(s.group_id)
                if old and old.id == a.id and old.phase == AttemptPhase.PENDING:
                    return old
                require(old == a, ConnectionCode.CANDIDATE_INVALID)
                require(self.clock() < a.expires_at, ConnectionCode.EXPIRED)
                require(self.clock() < observed_at + EVIDENCE_TTL, ConnectionCode.OBSERVATION_STALE)
                require(a.chat_id is not None and not tx.pending_changes(a.chat_id),
                        ConnectionCode.PENDING)
                pending = replace(
                    a, phase=AttemptPhase.PENDING, operation_id=operation_id,
                    epoch=epoch, observed_at=observed_at,
                )
                tx.put_attempt(pending)
                return pending
            a = phase(self.personal.run, authorize)
            if a.operation_id == operation_id:
                fresh_operation = operation_id
        self._recover(a, fresh_operation=fresh_operation)
        # Recheck fresh active session/enrollment and actual membership after
        # both stores committed. A revoked session never receives evidence.
        return self.verify(session_id)

    def _recover(self, a: Attempt, *, fresh_operation: UUID | None = None) -> None:
        """Resolve exactly one previously authorized durable operation.

        No user evidence is written here. After known revocation/expiry, the PG
        port resolves an already committed operation before its no-new-write deadline.
        """
        self._scope(a)
        if a.chat_id is None or a.operation_id is None or a.epoch is None or a.observed_at is None:
            raise ConnectionError(ConnectionCode.DEPENDENCY)
        self._drain_changes(a.chat_id)
        # Re-read the original authorization using only the stored attempt.
        # A known revocation permits reconciliation of an existing commit, not a new bind.
        def original_allowed(tx: PersonalTransaction) -> bool:
            try:
                current = self._validate_selection(tx.original_selection(a.session_id), a.session_id)
            except ConnectionError as exc:
                if exc.code in {ConnectionCode.SESSION, ConnectionCode.CONTEXT,
                                ConnectionCode.GROUP_REQUIRED, ConnectionCode.NOT_ENTITLED,
                                ConnectionCode.LK_REQUIRED, ConnectionCode.ENROLLMENT_REQUIRED,
                                ConnectionCode.CONSENTS_REQUIRED}:
                    return False
                raise
            return owns(a, current) and current.installer_entitled
        allowed = phase(self.personal.run, original_allowed)
        valid_until = min(a.expires_at, a.observed_at + EVIDENCE_TTL)
        refusal: ConnectionError | None = None
        if (self.live_enabled and allowed and self.clock() < valid_until
                and fresh_operation != a.operation_id):
            # A resumed uncommitted operation must re-observe actual rights.
            # A new confirmation already observed them inside this same budget.
            existing = phase(self.groups.binding, a.group_id)
            if existing is None:
                def reread(tx: PersonalTransaction) -> Selection | None:
                    return tx.original_selection(a.session_id) if original_allowed(tx) else None
                current = phase(self.personal.run, reread)
                if current is None:
                    allowed = False
                else:
                    try:
                        self._check(a.chat_id, current.telegram_user_id, installer=True)
                    except ConnectionError as exc:
                        if exc.code not in {ConnectionCode.BOT_MISSING, ConnectionCode.RIGHTS,
                                            ConnectionCode.NOT_MEMBER, ConnectionCode.NOT_ADMIN}:
                            raise
                        refusal = exc
                allowed = allowed and refusal is None and phase(self.personal.run, original_allowed)
        try:
            phase(
                self.groups.bind, a.group_id, a.chat_id, a.operation_id, a.epoch,
                valid_until, allow_new=allowed,
            )
        except ConnectionError as exc:
            # Unknown commit/dependency retains pending. Only positively
            # classified terminal conflicts may release the durable operation.
            if exc.code in {ConnectionCode.CHAT_CONFLICT, ConnectionCode.EXPIRED}:
                def fail(tx: PersonalTransaction) -> None:
                    if tx.attempt(a.group_id) == a:
                        tx.put_attempt(replace(a, phase=AttemptPhase.FAILED))
                phase(self.personal.run, fail)
                if refusal is not None and exc.code == ConnectionCode.EXPIRED:
                    raise refusal from None
                if (exc.code == ConnectionCode.EXPIRED and allowed
                        and self.clock() < a.expires_at
                        and self.clock() >= a.observed_at + EVIDENCE_TTL):
                    raise ConnectionError(ConnectionCode.OBSERVATION_STALE) from None
            raise
        def finish(tx: PersonalTransaction) -> None:
            old = tx.attempt(a.group_id)
            if old and old.id == a.id and old.phase == AttemptPhase.DONE:
                return
            require(old == a, ConnectionCode.DEPENDENCY)
            tx.put_attempt(replace(a, phase=AttemptPhase.DONE))
        phase(self.personal.run, finish)

    @bounded
    def verify(self, session_id: UUID) -> ConnectionView:
        s = self._get(session_id)
        def pending(tx: PersonalTransaction) -> Attempt | None:
            self._current(tx, s)
            a = tx.attempt(s.group_id)
            self._scope(a)
            return a if a and a.phase == AttemptPhase.PENDING else None
        a = phase(self.personal.run, pending)
        if a:
            self._recover(a)
        binding = phase(self.groups.binding, s.group_id)
        if binding is None:
            raise ConnectionError(ConnectionCode.WAITING)
        phase(self.personal.run, lambda tx: self._scope(tx.attempt(s.group_id), binding))
        self._drain_changes(binding.chat_id)
        binding = phase(self.groups.binding, s.group_id)
        if binding is None:
            raise ConnectionError(ConnectionCode.LOST)
        phase(self.personal.run, lambda tx: self._scope(tx.attempt(s.group_id), binding))
        member_epoch = phase(self.personal.run, lambda tx: tx.member_epoch(s.user_id, s.group_id))
        observed_at = self.clock()
        try:
            self._check(binding.chat_id, s.telegram_user_id, installer=False)
        except ConnectionError as exc:
            # A known user's negative observation fences only that user's evidence.
            if exc.code == ConnectionCode.NOT_MEMBER:
                def invalidate(tx: PersonalTransaction) -> None:
                    tx.invalidate_member(s.user_id, s.group_id)
                phase(self.personal.run, invalidate)
                raise
            installation = {
                ConnectionCode.BOT_MISSING: Installation.REMOVED,
                ConnectionCode.RIGHTS: Installation.INSUFFICIENT,
                ConnectionCode.DEPENDENCY: Installation.LOST,
            }.get(exc.code)
            change = PendingChange(binding.chat_id, uuid4(), installation)
            phase(self.personal.run, lambda tx: tx.put_pending_change(change))
            self._apply_change(change)
            raise
        require(self.clock() < observed_at + EVIDENCE_TTL, ConnectionCode.OBSERVATION_STALE)
        # Revalidate consent/session before a shared mutation; final record also revalidates.
        phase(self.personal.run, lambda tx: self._current(tx, s))
        # CAS rechecks epoch even if installation was already active.
        current = phase(self.groups.restore, binding, observed_at + EVIDENCE_TTL)
        require(current.chat_id == binding.chat_id, ConnectionCode.CHAT_CONFLICT)
        def record(tx: PersonalTransaction) -> None:
            self._current(tx, s)
            require(self.clock() < observed_at + EVIDENCE_TTL, ConnectionCode.OBSERVATION_STALE)
            require(not tx.pending_changes(current.chat_id), ConnectionCode.PENDING)
            require(tx.member_epoch(s.user_id, s.group_id) == member_epoch, ConnectionCode.PENDING)
            tx.put_evidence(Evidence(
                s.user_id, s.group_id, s.revision, current.revision, current.epoch,
                s.authorization_revision, observed_at, observed_at + EVIDENCE_TTL,
                member_epoch=member_epoch,
            ))
        phase(self.personal.run, record)
        result = self.state(session_id)
        require(result.status == "verified", ConnectionCode.PENDING)
        return result

    def _apply_change(self, change: PendingChange) -> None:
        phase(self.groups.invalidate, change.chat_id, change.operation_id, change.installation)
        phase(self.personal.run, lambda tx: tx.clear_pending_change(change))

    def _drain_changes(self, chat_id: int) -> None:
        changes = phase(self.personal.run, lambda tx: tx.pending_changes(chat_id))
        # Bounded recovery; leave excess work durable for a later request.
        for change in changes[:16]:
            self._apply_change(change)
        require(not phase(self.personal.run, lambda tx: tx.pending_changes(chat_id)), ConnectionCode.PENDING)

    @bounded
    def changed(self, event: ChangeEvent) -> None:
        self._gate()
        require(event.namespace == self.namespace and type(event.update_id) is int
                and 0 <= event.update_id < (1 << 64), ConnectionCode.DEPENDENCY)
        require(type(event.chat_id) is int and -(1 << 52) < event.chat_id < 0
                and type(event.bot_changed) is bool, ConnectionCode.DEPENDENCY)
        # Trusted normalized departure only. Resolve identity in YDB and chat in PG;
        # the member generation + dedup receipt are written atomically in YDB.
        require(not event.bot_changed or event.departed_telegram_id is None, ConnectionCode.DEPENDENCY)
        if self.live_enabled:
            linked = phase(self.groups.binding_by_chat, event.chat_id)
            if linked is not None:
                phase(self.personal.run, lambda tx: self._scope(tx.attempt(linked.group_id), linked))
        if not event.bot_changed and event.departed_telegram_id is not None:
            require(type(event.departed_telegram_id) is int
                    and 0 < event.departed_telegram_id < (1 << 52), ConnectionCode.DEPENDENCY)
            binding = phase(self.groups.binding_by_chat, event.chat_id)
            if binding is not None:
                def targeted(tx: PersonalTransaction) -> bool:
                    require(tx.start_receipt(event.namespace, event.update_id) is None,
                            ConnectionCode.DEPENDENCY)
                    receipt = tx.event(event.namespace, event.update_id)
                    if receipt is not None:
                        require(receipt.chat_id == event.chat_id and not receipt.bot_changed
                                and receipt.departed_telegram_id == event.departed_telegram_id,
                                ConnectionCode.DEPENDENCY)
                        return receipt.applied
                    user = tx.resolve_member(event.departed_telegram_id or 0, binding.group_id)
                    if user is None:
                        return False
                    tx.invalidate_member(user, binding.group_id)
                    tx.put_event(event.namespace, event.update_id,
                                 EventReceipt(uuid4(), event.chat_id, False, True, event.departed_telegram_id))
                    return True
                if phase(self.personal.run, targeted):
                    return
        def reserve(tx: PersonalTransaction) -> EventReceipt:
            receipt = tx.event(event.namespace, event.update_id)
            require(tx.start_receipt(event.namespace, event.update_id) is None,
                    ConnectionCode.DEPENDENCY)
            if receipt:
                require(
                    receipt.chat_id == event.chat_id and receipt.bot_changed == event.bot_changed
                    and receipt.departed_telegram_id == event.departed_telegram_id,
                    ConnectionCode.DEPENDENCY,
                )
            else:
                receipt = EventReceipt(uuid4(), event.chat_id, event.bot_changed,
                                       departed_telegram_id=event.departed_telegram_id)
                tx.put_event(event.namespace, event.update_id, receipt)
            if not receipt.applied:
                tx.put_pending_change(PendingChange(
                    receipt.chat_id, receipt.operation_id,
                    Installation.LOST if receipt.bot_changed else None,
                ))
            return receipt
        receipt = phase(self.personal.run, reserve)
        if receipt.applied:
            return
        self._apply_change(PendingChange(
            receipt.chat_id, receipt.operation_id,
            Installation.LOST if receipt.bot_changed else None,
        ))
        def done(tx: PersonalTransaction) -> None:
            current = tx.event(event.namespace, event.update_id)
            require(current is not None and current.operation_id == receipt.operation_id,
                    ConnectionCode.DEPENDENCY)
            tx.put_event(event.namespace, event.update_id, replace(receipt, applied=True))
        phase(self.personal.run, done)
