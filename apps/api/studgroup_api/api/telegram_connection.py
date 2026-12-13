"""Test-gated feature routes; only internal synthetic evidence is accepted."""
from collections.abc import Callable
from datetime import datetime
from typing import Literal, cast
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from studgroup_api.api.errors import error_response
from studgroup_api.api.registration import (
    RegistrationRoute,
    context_id,
    context_schema,
    cookie_token,
    gate,
    responses,
    success,
)
from studgroup_api.application.telegram_connection import TelegramConnectionService
from studgroup_api.application.telegram_connection_budget import bounded
from studgroup_api.domain.telegram_connection import (
    ConnectionCode,
    ConnectionError,
    ConnectionView,
    Issued,
)

PREFIX = "/registration/telegram-connection"
CONNECTION_PATHS = frozenset({PREFIX, PREFIX + "/attempt", PREFIX + "/confirm", PREFIX + "/verify"})
router = APIRouter(route_class=RegistrationRoute)
Factory = Callable[[str | None, str | None], tuple[TelegramConnectionService, UUID]]

ERRORS: dict[ConnectionCode, tuple[int, str]] = {
    ConnectionCode.GROUP_REQUIRED: (409, "Verified academic group required"),
    ConnectionCode.LK_REQUIRED: (409, "University account verification required"),
    ConnectionCode.ENROLLMENT_REQUIRED: (409, "Independent academic enrollment confirmation required"),
    ConnectionCode.CONSENTS_REQUIRED: (403, "Both current university consents required"),
    ConnectionCode.OBSERVATION_STALE: (409, "Membership observation expired"),
    ConnectionCode.WAITING: (409, "Waiting for a group installer"),
    ConnectionCode.NOT_ENTITLED: (409, "Connection not permitted for this participant"),
    ConnectionCode.ALREADY_LINKED: (409, "Group chat already linked"),
    ConnectionCode.PENDING: (409, "Connection operation pending"),
    ConnectionCode.EXPIRED: (409, "Connection attempt expired"),
    ConnectionCode.CANDIDATE_INVALID: (409, "Invalid connection candidate"),
    ConnectionCode.CHAT_CONFLICT: (409, "Chat connection conflict"),
    ConnectionCode.BOT_MISSING: (409, "Bot not present"),
    ConnectionCode.RIGHTS: (409, "Bot administrator permissions insufficient"),
    ConnectionCode.NOT_MEMBER: (403, "Chat membership not confirmed"),
    ConnectionCode.NOT_ADMIN: (403, "Installer must be a chat administrator"),
    ConnectionCode.LOST: (409, "Group chat connection unavailable"),
    ConnectionCode.DEPENDENCY: (503, "Connection dependency unavailable"),
    ConnectionCode.SESSION: (401, "Session is invalid or expired"),
    ConnectionCode.CONTEXT: (409, "Registration session context mismatch"),
}


class EmptyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ConfirmRequest(EmptyRequest):
    candidate_id: UUID

    @field_validator("candidate_id", mode="before")
    @classmethod
    def parse_candidate(cls, value: object) -> UUID:
        if not isinstance(value, str):
            raise ValueError("Invalid candidate")
        try:
            parsed = UUID(value)
        except ValueError:
            raise ValueError("Invalid candidate") from None
        if str(parsed) != value:
            raise ValueError("Invalid candidate")
        return parsed


class CandidateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate_id: UUID
    label: str = Field(min_length=1, max_length=128)


class ConnectionStateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    group_id: UUID
    mode: Literal["install", "verify"]
    status: Literal[
        "not_started", "awaiting_bot", "candidate_ready", "pending", "verified", "expired",
        "bot_missing", "insufficient_permissions", "not_member", "connection_lost", "observation_stale",
    ]
    action: Literal["install", "wait_for_installer", "await_bot", "confirm", "recover", "verify", "none"]
    candidate: CandidateResponse | None
    attempt_expires_at: datetime | None
    verified_at: datetime | None
    registration_complete: Literal[False]
    access_scope: Literal["registration"]


class AttemptIssuedResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection: ConnectionStateResponse
    launch_url: str | None
    expires_at: datetime


def state_dto(view: ConnectionView) -> ConnectionStateResponse:
    return ConnectionStateResponse.model_validate({
        "group_id": view.group_id, "mode": view.mode, "status": view.status, "action": view.action,
        "candidate": CandidateResponse(candidate_id=view.candidate_id, label=view.label)
        if view.candidate_id is not None and view.label is not None
        and view.status == "candidate_ready" else None,
        "attempt_expires_at": view.attempt_expires_at, "verified_at": view.verified_at,
        "registration_complete": False, "access_scope": "registration",
    })


def issued_dto(issued: Issued) -> AttemptIssuedResponse:
    return AttemptIssuedResponse(
        connection=state_dto(issued.connection), launch_url=issued.launch_url,
        expires_at=issued.expires_at,
    )


def resolve(request: Request) -> tuple[TelegramConnectionService, UUID]:
    gate(request)
    factory = getattr(request.app.state, "telegram_connection_factory", None)
    if not callable(factory):
        raise ConnectionError(ConnectionCode.DEPENDENCY)
    return cast(Factory, factory)(cookie_token(request), context_id(request))


def failure(request: Request, exc: ConnectionError) -> JSONResponse:
    status, message = ERRORS[exc.code]
    return error_response(
        request, status, exc.code.value, message, {"Cache-Control": "no-store"},
    )


@router.get(
    PREFIX, response_model=ConnectionStateResponse, operation_id="getTelegramConnection",
    responses={200: success(), **responses(401, 403, 409, 422, 503, 500)},
    openapi_extra=context_schema(True),
)
@bounded
def state(request: Request) -> ConnectionStateResponse | JSONResponse:
    try:
        svc, sid = resolve(request)
        return state_dto(svc.state(sid))
    except ConnectionError as exc:
        return failure(request, exc)


@router.post(
    PREFIX + "/attempt", response_model=AttemptIssuedResponse,
    operation_id="issueTelegramConnectionAttempt",
    responses={200: success(), **responses(401, 403, 409, 413, 415, 422, 503, 500)},
    openapi_extra=context_schema(True),
)
@bounded
def issue(request: Request, body: EmptyRequest) -> AttemptIssuedResponse | JSONResponse:
    try:
        svc, sid = resolve(request)
        return issued_dto(svc.issue(sid))
    except ConnectionError as exc:
        return failure(request, exc)


@router.post(
    PREFIX + "/confirm", response_model=ConnectionStateResponse,
    operation_id="confirmTelegramConnection",
    responses={200: success(), **responses(401, 403, 409, 413, 415, 422, 503, 500)},
    openapi_extra=context_schema(True),
)
@bounded
def confirm(request: Request, body: ConfirmRequest) -> ConnectionStateResponse | JSONResponse:
    try:
        svc, sid = resolve(request)
        return state_dto(svc.confirm(sid, body.candidate_id))
    except ConnectionError as exc:
        return failure(request, exc)


@router.post(
    PREFIX + "/verify", response_model=ConnectionStateResponse,
    operation_id="verifyTelegramMembership",
    responses={200: success(), **responses(401, 403, 409, 413, 415, 422, 503, 500)},
    openapi_extra=context_schema(True),
)
@bounded
def verify(request: Request, body: EmptyRequest) -> ConnectionStateResponse | JSONResponse:
    try:
        svc, sid = resolve(request)
        return state_dto(svc.verify(sid))
    except ConnectionError as exc:
        return failure(request, exc)


@router.delete(
    PREFIX + "/attempt", response_model=ConnectionStateResponse,
    operation_id="cancelTelegramConnectionAttempt",
    responses={200: success(), **responses(401, 403, 409, 422, 503, 500)},
    openapi_extra=context_schema(True),
)
@bounded
def cancel(request: Request) -> ConnectionStateResponse | JSONResponse:
    try:
        svc, sid = resolve(request)
        return state_dto(svc.cancel(sid))
    except ConnectionError as exc:
        return failure(request, exc)
