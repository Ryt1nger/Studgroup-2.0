"""Authenticated private observations for step four, never enrollment evidence."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import APIRouter, Request, Response
from starlette.concurrency import run_in_threadpool

from studgroup_api.adapters.admin_diagnostics import Code, publish
from studgroup_api.adapters.telegram_updates import (
    MAX_UPDATE_BYTES,
    SECRET_HEADER,
    TelegramUpdateHandler,
    UpdateRejected,
)
from studgroup_api.application.client_admission import valid_collection, valid_enrollment
from studgroup_api.application.onboarding_chat import TTL, Observation, OnboardingChat, Owner
from studgroup_api.application.registration import is_active
from studgroup_api.application.telegram_connection import require
from studgroup_api.application.telegram_connection_budget import bounded
from studgroup_api.domain.telegram_connection import (
    ChangeEvent,
    ConnectionCode,
    ConnectionError,
    Installation,
    StartEvent,
)
from studgroup_api.domain.university_account import ConsentStatus, view
from studgroup_api.storage.bootstrap_ydb import current_task
from studgroup_api.storage.telegram_connection_ydb import validated_native
from studgroup_api.storage.ydb_repository import YdbRepository, timestamp, uuid_value

TABLE = "telegram_onboarding"
router = APIRouter()


def clock() -> datetime:
    return datetime.now(UTC)


def observe(repo: Any, owner: Owner) -> Observation | None:
    row = repo.one(TABLE, str(owner.user_id))
    if not row or (row["group_id"], row["selection_revision"], row["account_revision"],
                   row["bot_namespace"]) != (str(owner.group), owner.revision, owner.account, owner.namespace):
        return None
    return Observation(owner, uuid_value(row["session_id"]), uuid_value(row["attempt_id"]),
                       row["token_digest"], timestamp(row["expires_at"]), row["chat_id"],
                       row["label"], row["confirmed"], timestamp(row["checked_at"]))


def persist(repo: Any, owner: Owner, row: Observation | None) -> None:
    values = {"user_id": str(owner.user_id)}
    if row is None:
        decl, params = repo.parameters(TABLE, values)
        repo.rows(f"{decl}\nDELETE FROM {TABLE} WHERE user_id = $user_id;", params)
        return
    require(row.owner == owner, ConnectionCode.CONTEXT)
    fields = dict(values, group_id=str(owner.group), selection_revision=owner.revision,
                  account_revision=owner.account, bot_namespace=owner.namespace, session_id=str(row.session),
                  attempt_id=str(row.attempt), token_digest=row.digest, expires_at=row.expires,
                  chat_id=row.chat, label=row.label, confirmed=row.confirmed, checked_at=row.checked)
    decl, params = repo.parameters(TABLE, fields)
    columns = ", ".join(fields)
    names = ", ".join(f"${k}" for k in fields)
    repo.rows(f"{decl}\nUPSERT INTO {TABLE} ({columns}) VALUES ({names});", params)


class OnboardingBoundary:
    def __init__(self, registration: Any, bot: Any, groups: Any, *,
                 promotion_allowed: frozenset[int] = frozenset()) -> None:
        self.registration, self.bot, self.groups = registration, bot, groups
        self.store = registration.database
        # Only the explicitly enabled closed collection pilot can promote a
        # confirmed observation. No new public registration entitlement.
        self.promotion_allowed = promotion_allowed

    def owner(self, repo: Any, uid: UUID) -> Owner:
        selection = repo.get_group_selection(uid)
        require(selection is not None, ConnectionCode.GROUP_REQUIRED)
        account = repo.university_account_state(uid, selection.group.institution_id)
        state = view(account)
        require(account.saved and state.storage_consent_status == state.access_consent_status
                == ConsentStatus.ACCEPTED, ConnectionCode.CONSENTS_REQUIRED)
        return Owner(uid, selection.group.id, selection.version, account.revision,
                     repo.identity_telegram_id(uid), self.bot.config.namespace)

    def for_request(self, token: str | None, context: str | None) -> tuple[OnboardingChat, UUID]:
        def transaction(sid: UUID | None, fn: Any) -> Any:
            def work(repo: Any) -> Any:
                auth = self.registration.require_session(repo, token, context)
                if sid is None:
                    return auth.id
                require(sid == auth.id, ConnectionCode.CONTEXT)
                owner = self.owner(repo, auth.user_id)
                return fn(owner, observe(repo, owner), lambda row: persist(repo, owner, row))
            return validated_native(self.store, work)
        # The header is a routing hint only. Every operation starts with a
        # validated transaction that authenticates cookie AND context, and
        # repeats both checks on commit. Avoid a third auth-only transaction.
        try:
            sid = UUID(context or "")
        except ValueError:
            # Preserve the authentication error precedence for missing/bad headers.
            sid = transaction(None, None)
        return OnboardingChat(transaction, self.bot, self.groups, clock), sid

    def _eligible(self, repo: Any, token: str | None, context: str | None) -> tuple[Owner, Observation, str, str, datetime] | None:
        if isinstance(repo, YdbRepository):
            repo.reuse_snapshot_reads()
        auth = self.registration.require_session(repo, token, context)
        # No binding can be promoted before collection succeeds. Avoid repeated
        # consent, identity and chat reads on every poll for an unfinished job.
        job = repo.one("personal_bootstrap_jobs", str(auth.user_id))
        if not job or job["status"] != "succeeded":
            return None
        task = current_task(repo, auth.user_id)
        if task is None:
            return None
        owner = self.owner(repo, auth.user_id)
        if owner.actor not in self.promotion_allowed:
            return None
        observation = observe(repo, owner)
        if not observation or not observation.confirmed or observation.chat >= 0:
            return None
        account = repo.university_account_state(auth.user_id, task.institution_id)
        proof = repo.one("client_enrollment", str(auth.user_id))
        collection = repo.one("personal_collection", str(auth.user_id))
        if not proof or not collection:
            return None
        proof = {**proof, "valid_until": timestamp(proof["valid_until"])}
        now = clock()
        if not valid_enrollment(proof, job, account, owner.user_id, owner.group, owner.revision, now):
            return None
        collection = {**collection, "expires_at": timestamp(collection["expires_at"])}
        if not valid_collection(collection, job, proof, owner.account, owner.revision, now):
            return None
        return (owner, observation, proof["verification_revision"], proof["enrollment_revision"],
                min(proof["valid_until"], timestamp(collection["expires_at"])))

    @bounded
    def reconcile(self, token: str | None, context: str | None) -> bool:
        """Promote a selected chat only after authoritative own-account collection.

        The confirmation attempt UUID is the stable PG operation key. Fresh
        Telegram observations and a second YDB authorization check precede a
        new bind. An unknown PG commit is reconciled on the next poll; no
        failed/expired observation grants product access.
        """
        if not self.promotion_allowed:
            return False
        def read(repo: Any) -> tuple[Owner, Observation, str, str, datetime] | None:
            return self._eligible(repo, token, context)
        initial = validated_native(self.store, read)
        if initial is None:
            return False
        owner, observation, _, _, evidence_expiry = initial
        binding = self.groups.binding(owner.group)
        if binding and binding.chat_id != observation.chat:
            return False  # never silently switch a group's selected chat
        now = clock()
        if binding and binding.installation == Installation.ACTIVE and now < observation.checked + TTL:
            return True
        epoch = self.groups.epoch(observation.chat)
        bot = self.bot.bot(observation.chat)
        member = self.bot.member(observation.chat, owner.actor)
        if not bot.known or not member.known:
            raise ConnectionError(ConnectionCode.DEPENDENCY)
        if not bot.bot_ready or not member.present or (not binding and not member.administrator):
            # Require explicit re-verification of the chosen chat, not repeated
            # unsuccessful Bot API requests on every preparation poll.
            def clear(repo: Any) -> None:
                if read(repo) == initial:
                    persist(repo, owner, None)
            validated_native(self.store, clear)
            return False
        # Sixty seconds is sufficient for the verified PG operation and makes
        # an old authorization unusable if the service is delayed.
        valid_until = min(now + timedelta(seconds=60), evidence_expiry)
        if validated_native(self.store, read) != initial or clock() >= valid_until:
            return False
        changed = not binding or binding.installation != Installation.ACTIVE
        if changed:
            publish(Code.TELEGRAM_BINDING_STARTED, run=observation.attempt)
        try:
            if binding is None:
                binding = self.groups.bind(owner.group, observation.chat, observation.attempt, epoch, valid_until)
            elif binding.installation != Installation.ACTIVE:
                binding = self.groups.restore(binding, valid_until)
        except ConnectionError:
            publish(Code.TELEGRAM_BINDING_NOT_SAVED, run=observation.attempt)
            raise
        if binding.chat_id != observation.chat or binding.installation != Installation.ACTIVE:
            return False
        def finish(repo: Any) -> bool:
            if read(repo) != initial:
                return False
            persist(repo, owner, replace(observation, checked=clock()))
            return True
        completed = validated_native(self.store, finish)
        if changed:
            publish(Code.TELEGRAM_BINDING_SAVED if completed else Code.TELEGRAM_BINDING_NOT_SAVED,
                    run=observation.attempt)
        return completed

    def start(self, event: StartEvent) -> bool:
        def work(repo: Any) -> bool:
            account = repo.one("telegram_accounts", event.actor_id)
            if not account:
                return False
            uid = uuid_value(account["user_id"])
            if not repo.one(TABLE, str(uid)):
                return False
            owner = self.owner(repo, uid)
            row = observe(repo, owner)
            claimed = row.claim(event, clock()) if row else None
            if not claimed:
                return False
            auth = repo.auth(claimed.session)
            if auth.user_id != uid or not is_active(auth, clock()):
                return False
            persist(repo, owner, claimed)
            return True
        return validated_native(self.store, work)

    def changed(self, event: ChangeEvent) -> None:
        # Invalidate observations and any permanent pilot binding. Never grant rights from a membership update.
        def work(repo: Any) -> None:
            decl, params = repo.parameters(TABLE, {"chat_id": event.chat_id, "bot_namespace": event.namespace})
            repo.rows(f"{decl}\nDELETE FROM {TABLE} WHERE chat_id = $chat_id AND bot_namespace = $bot_namespace AND confirmed = true;", params)
        if event.bot_changed:
            if self.promotion_allowed:
                operation = uuid5(NAMESPACE_URL, f"studgroup:telegram:{event.namespace}:{event.update_id}:bot")
                self.groups.invalidate(event.chat_id, operation, Installation.LOST)
            validated_native(self.store, work)
        elif event.departed_telegram_id:
            def remove(repo: Any) -> None:
                account = repo.one("telegram_accounts", event.departed_telegram_id)
                if account:
                    row = repo.one(TABLE, account["user_id"])
                    if row and row["chat_id"] == event.chat_id and row["bot_namespace"] == event.namespace:
                        decl, params = repo.parameters(TABLE, {"user_id": account["user_id"]})
                        repo.rows(f"{decl}\nDELETE FROM {TABLE} WHERE user_id = $user_id;", params)
            validated_native(self.store, remove)


@router.post("/telegram/onboarding", include_in_schema=False)
async def webhook(request: Request) -> Response:
    handler: TelegramUpdateHandler | None = getattr(request.app.state, "onboarding_updates", None)
    if handler is None:
        return Response(status_code=404)
    headers = request.headers.getlist(SECRET_HEADER)
    try:
        handler.authenticate(headers)
        payload = bytearray()
        async for chunk in request.stream():
            if len(payload) + len(chunk) > MAX_UPDATE_BYTES:
                return Response(status_code=413)
            payload.extend(chunk)
        await run_in_threadpool(handler.handle, headers, bytes(payload))
    except UpdateRejected as error:
        return Response(status_code=error.status)
    except ConnectionError as error:
        if error.code == ConnectionCode.DEPENDENCY:
            return Response(status_code=503)
    return Response(status_code=204)
