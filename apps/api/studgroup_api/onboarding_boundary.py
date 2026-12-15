"""Authenticated private observations for step four, never enrollment evidence."""
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response
from starlette.concurrency import run_in_threadpool

from studgroup_api.adapters.telegram_updates import (
    MAX_UPDATE_BYTES,
    SECRET_HEADER,
    TelegramUpdateHandler,
    UpdateRejected,
)
from studgroup_api.application.onboarding_chat import Observation, OnboardingChat, Owner
from studgroup_api.application.registration import is_active
from studgroup_api.application.telegram_connection import require
from studgroup_api.domain.telegram_connection import (
    ChangeEvent,
    ConnectionCode,
    ConnectionError,
    StartEvent,
)
from studgroup_api.domain.university_account import ConsentStatus, view
from studgroup_api.storage.telegram_connection_ydb import validated_native
from studgroup_api.storage.ydb_repository import timestamp, uuid_value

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
    def __init__(self, registration: Any, bot: Any, groups: Any) -> None:
        self.registration, self.bot, self.groups = registration, bot, groups
        self.store = registration.database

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
        return OnboardingChat(transaction, self.bot, self.groups, clock), transaction(None, None)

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
        # Invalidate observations only. Never grant rights from a membership update.
        def work(repo: Any) -> None:
            decl, params = repo.parameters(TABLE, {"chat_id": event.chat_id, "bot_namespace": event.namespace})
            repo.rows(f"{decl}\nDELETE FROM {TABLE} WHERE chat_id = $chat_id AND bot_namespace = $bot_namespace AND confirmed = true;", params)
        if event.bot_changed:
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
