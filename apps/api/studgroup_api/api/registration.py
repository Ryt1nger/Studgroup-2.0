import json
import re
from collections.abc import Callable, Coroutine
from datetime import datetime
from typing import Any, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from starlette.requests import ClientDisconnect
from starlette.types import Message

from studgroup_api.adapters.telegram_live_config import TelegramLiveSettings
from studgroup_api.api.errors import error_response
from studgroup_api.api.schemas import ErrorResponse, HealthResponse
from studgroup_api.application.registration import RegistrationService
from studgroup_api.config import Settings
from studgroup_api.domain.health import DependencyUnavailable
from studgroup_api.domain.registration import (
    PILOT_CONSENT_VERSION,
    SESSION_LIFETIME_SECONDS,
    RegistrationCode,
    RegistrationError,
    RegistrationState,
    RegistrationStep,
)
from studgroup_api.domain.registration_store import RegistrationStore
from studgroup_api.staging_targets import pilot_origin

COOKIE = "__Host-sg_registration"
CONTEXT_HEADER = "X-Registration-Session-ID"
PILOT_PATHS = frozenset({"/auth/telegram", "/registration/state", "/registration/profile",
                         "/auth/session", "/registration/institutions", "/registration/academic-group"})
BODY_LIMIT = 32768
REGISTRATION_PATHS = frozenset({
    "/auth/telegram", "/registration/state", "/registration/profile", "/auth/session",
    "/registration/institutions", "/registration/academic-group",
    "/registration/university-account", "/registration/university-account/consent",
    "/registration/telegram-connection", "/registration/telegram-connection/attempt",
    "/registration/telegram-connection/confirm", "/registration/telegram-connection/verify",
    "/registration/preparation", "/registration/complete",
})

ERRORS: dict[RegistrationCode, tuple[int, str]] = {
    RegistrationCode.INVALID_PROOF: (401, "Invalid Telegram launch proof"),
    RegistrationCode.EXPIRED_PROOF: (401, "Telegram launch proof expired"),
    RegistrationCode.REPLAY: (409, "Telegram launch proof already consumed"),
    RegistrationCode.INVALID_SESSION: (401, "Session is invalid or expired"),
    RegistrationCode.CONTEXT_MISMATCH: (409, "Registration session context mismatch"),
    RegistrationCode.CONSENT_REQUIRED: (403, "Explicit test consent required"),
    RegistrationCode.ORIGIN_NOT_ALLOWED: (403, "Request origin not allowed"),
    RegistrationCode.TOO_LARGE: (413, "Request body too large"),
    RegistrationCode.UNSUPPORTED_MEDIA: (415, "JSON content type required"),
    RegistrationCode.VALIDATION: (422, "Invalid request"),
    RegistrationCode.DISABLED: (503, "Registration is disabled"),
    RegistrationCode.INSTITUTION_NOT_SUPPORTED: (422, "Institution is not supported"),
    RegistrationCode.GROUP_CODE_INVALID: (422, "Invalid academic group code"),
    RegistrationCode.STEP_CONFLICT: (409, "Registration step conflict"),
    RegistrationCode.GROUP_UNAVAILABLE: (409, "Academic group unavailable"),
    RegistrationCode.LK_REJECTED: (422, "University login rejected"),
    RegistrationCode.LK_ACTION: (409, "University verification required"),
    RegistrationCode.LK_UNAVAILABLE: (503, "University login unavailable"),
    RegistrationCode.LK_CONSENT: (403, "Both current synthetic consents are required"),
    RegistrationCode.LK_REVISION: (409, "University account revision conflict"),
    RegistrationCode.LK_OPERATION: (409, "Operation ID conflict"),
    RegistrationCode.LK_ENCRYPTION: (503, "Credential encryption unavailable"),
    RegistrationCode.PREPARATION_REQUIRED: (409, "Required preparation or authorization evidence missing"),
}


def registration_error_response(request: Request, exc: RegistrationError) -> JSONResponse:
    status, message = ERRORS[exc.code]
    return error_response(request, status, exc.code.value, message)


class TestConsent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: str = Field(min_length=1, max_length=64)
    accepted: bool


class TelegramAuthRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    init_data: str = Field(min_length=1, max_length=16384)
    test_consent: TestConsent | None = None


class SaveProfileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    display_name: str = Field(min_length=1, max_length=256)


class AcademicGroupResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    institution_id: str
    group_code: str


class RegistrationStateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: UUID
    registration_session_id: UUID
    display_name: str | None = Field(min_length=1, max_length=80)
    next_step: RegistrationStep
    academic_group: AcademicGroupResponse | None
    registration_complete: bool
    access_scope: Literal["registration", "product"]
    session_expires_at: datetime


def dto(state: RegistrationState) -> RegistrationStateResponse:
    return RegistrationStateResponse(
        user_id=state.user_id,
        registration_session_id=state.registration_session_id,
        display_name=state.display_name,
        next_step=state.next_step,
        academic_group=None if state.academic_group is None else AcademicGroupResponse(
            id=state.academic_group.id, institution_id=state.academic_group.institution_id,
            group_code=state.academic_group.group_code,
        ),
        registration_complete=state.registration_complete,
        access_scope=state.access_scope,
        session_expires_at=state.session_expires_at,
    )


def projected_dto(
    request: Request, state: RegistrationState, token: str | None = None,
) -> RegistrationStateResponse:
    settings = cast(Settings, request.app.state.settings)
    if settings.staging_identity_enabled and not settings.staging_client:
        if state.registration_complete or state.preparation_receipt or state.access_scope != "registration":
            raise RegistrationError(RegistrationCode.DISABLED)
        return dto(state)
    # Incomplete legacy steps need no cross-store read. Completed users and
    # successful personal preparation need a fresh server authorization check.
    if state.registration_complete or state.preparation_receipt:
        from studgroup_api.api.bootstrap import bootstrap_service

        try:
            state = bootstrap_service(request).inspect(
                token if token is not None else cookie_token(request), str(state.registration_session_id),
            ).state
        except DependencyUnavailable:
            # Preserve identity/onboarding recovery, never a positive access
            # decision when a dependency is unavailable after authentication.
            pass
    return dto(state)


def gate(request: Request) -> Settings:
    settings = cast(Settings, request.app.state.settings)
    if settings.environment == "production" and settings.registration_client_origin:
        return settings
    if settings.environment == "staging" and settings.staging_identity_enabled:
        path = getattr(request.scope.get("route"), "path", None)
        if path not in (REGISTRATION_PATHS if settings.staging_client else PILOT_PATHS) or getattr(request.app.state, "pilot_telegram_config", None) is None:
            raise RegistrationError(RegistrationCode.DISABLED)
        return settings
    if (
        settings.environment != "test"
        or not settings.registration_test_enabled
        or settings.registration_test_signing_key is None
    ):
        raise RegistrationError(RegistrationCode.DISABLED)
    return settings


def unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


class RegistrationRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            settings = gate(request)
            origin = settings.registration_client_origin or (
                pilot_origin(settings.staging_vps_enabled) if settings.staging_identity_enabled else settings.registration_test_origin
            )
            if f"{request.url.scheme}://{request.url.netloc}" != origin or (
                request.method != "GET" and request.headers.getlist("origin") != [origin]
            ):
                raise RegistrationError(RegistrationCode.ORIGIN_NOT_ALLOWED)
            if request.url.query:
                raise RegistrationError(RegistrationCode.VALIDATION)
            if request.method in {"POST", "PUT"}:
                content_types = request.headers.getlist("content-type")
                if len(content_types) != 1 or (
                    content_types[0].split(";", 1)[0].strip().lower() != "application/json"
                ):
                    raise RegistrationError(RegistrationCode.UNSUPPORTED_MEDIA)
                body = bytearray()
                try:
                    async for chunk in request.stream():
                        if len(body) + len(chunk) > BODY_LIMIT:
                            raise RegistrationError(RegistrationCode.TOO_LARGE)
                        body.extend(chunk)
                except ClientDisconnect:
                    raise RegistrationError(RegistrationCode.VALIDATION) from None
                if self.path in {"/registration/university-account", "/registration/complete"} or self.path.startswith("/registration/telegram-connection"):
                    try:
                        json.loads(body, object_pairs_hook=unique_json_object)
                    except (ValueError, UnicodeError, RecursionError):
                        raise RegistrationError(RegistrationCode.VALIDATION) from None
                # Replay only the bounded body into FastAPI's standard strict DTO parser.
                delivered = False

                async def receive() -> Message:
                    nonlocal delivered
                    if not delivered:
                        delivered = True
                        return {"type": "http.request", "body": bytes(body), "more_body": False}
                    return await request.receive()

                return await original(Request(request.scope, receive=receive))
            if request.method == "DELETE" and self.path in {"/registration/university-account", "/registration/telegram-connection/attempt"}:
                try:
                    async for chunk in request.stream():
                        if chunk:
                            raise RegistrationError(RegistrationCode.VALIDATION)
                except ClientDisconnect:
                    raise RegistrationError(RegistrationCode.VALIDATION) from None
            return await original(request)

        return handler


def service(request: Request) -> RegistrationService:
    settings = gate(request)
    if settings.registration_client_origin and settings.registration_client_bot_token:
        return RegistrationService(
            cast(RegistrationStore, request.app.state.registration_store),
            settings.registration_client_bot_token.get_secret_value(), consent_version=None,
        )
    if settings.staging_identity_enabled:
        live = cast(TelegramLiveSettings, request.app.state.pilot_telegram_config)
        return RegistrationService(
            cast(RegistrationStore, request.app.state.registration_store), live.token(),
            consent_version=None if settings.staging_client else PILOT_CONSENT_VERSION,
            allowed_ids=settings.pilot_telegram_ids(),
        )
    key = settings.registration_test_signing_key
    if key is None:
        raise RegistrationError(RegistrationCode.DISABLED)
    return RegistrationService(cast(RegistrationStore, request.app.state.registration_store), key.get_secret_value())


def cookie_token(request: Request) -> str | None:
    # Do not let duplicate cookie names silently select another session.
    tokens: list[str] = []
    for header in request.headers.getlist("cookie"):
        for part in header.split(";"):
            name, sep, value = part.strip().partition("=")
            if sep and name == COOKIE:
                tokens.append(value)
    if len(tokens) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{43}", tokens[0]):
        return None
    return tokens[0]


def context_id(request: Request) -> str | None:
    values = request.headers.getlist(CONTEXT_HEADER)
    if not values:
        return None
    return values[0] if len(values) == 1 else ""


def set_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        COOKIE, token, max_age=SESSION_LIFETIME_SECONDS,
        secure=True, httponly=True, samesite="lax", path="/",
    )


def clear_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="lax", path="/")


def responses(*codes: int) -> dict[int | str, dict[str, Any]]:
    result: dict[int | str, dict[str, Any]] = {
        status: {
            "model": ErrorResponse,
            "description": {
                401: "Invalid or expired identity/session",
                403: "Origin or synthetic consent rejected",
                409: "Proof replay or session context mismatch",
                413: "Request body too large",
                415: "JSON content type required",
                422: "Invalid request",
                503: "Registration disabled or database unavailable",
                500: "Internal server error",
            }[status],
        }
        for status in codes
    }
    for value in result.values():
        value["headers"] = {
            "X-Request-ID": {"schema": {"type": "string", "format": "uuid"}},
            "Cache-Control": {"schema": {"type": "string", "const": "no-store"}},
        }
    return result


def success(cookie: bool = False) -> dict[str, Any]:
    headers: dict[str, Any] = {
        "X-Request-ID": {"schema": {"type": "string", "format": "uuid"}},
        "Cache-Control": {"schema": {"type": "string", "const": "no-store"}},
    }
    if cookie:
        headers["Set-Cookie"] = {
            "schema": {"type": "string"},
            "description": "Secure HttpOnly registration cookie; only on issuance or matched logout.",
        }
    return {"headers": headers}


def context_schema(required: bool, auth: bool = False, logout: bool = False) -> dict[str, Any]:
    description = (
        "Optional prior instance context; supplied context must match a known cookie."
        if auth else
        "Required with a known cookie. Missing, malformed, duplicate or mismatch: 409."
    )
    return {
        "parameters": [{
            "name": CONTEXT_HEADER, "in": "header", "required": required,
            "description": description, "schema": {"type": "string", "format": "uuid"},
        }],
        # Explicit security is documented on the generated operation; the
        # service performs authoritative cookie + context validation itself.
        "security": [] if auth else (
            [{}, {"RegistrationCookie": []}] if logout else [{"RegistrationCookie": []}]
        ),
    }


router = APIRouter(route_class=RegistrationRoute)


@router.post(
    "/auth/telegram", response_model=RegistrationStateResponse,
    operation_id="authenticateTelegram",
    responses={200: success(cookie=True), **responses(401, 403, 409, 413, 415, 422, 503, 500)},
    openapi_extra=context_schema(False, auth=True),
)
def authenticate_telegram(
    request: Request, response: Response, body: TelegramAuthRequest
) -> RegistrationStateResponse:
    auth = service(request)
    consent = body.test_consent
    if auth.consent_version is not None and consent is None:
        raise RegistrationError(RegistrationCode.VALIDATION)
    state, token = auth.authenticate(
        body.init_data, consent.version if consent else None, consent.accepted if consent else False,
        cookie_token(request), context_id(request),
    )
    if token is not None:
        set_cookie(response, token)
    return projected_dto(request, state, token)


@router.get(
    "/registration/state", response_model=RegistrationStateResponse,
    operation_id="getRegistrationState",
    responses={200: success(), **responses(401, 403, 409, 422, 503, 500)},
    openapi_extra=context_schema(True),
)
def get_registration_state(request: Request) -> RegistrationStateResponse:
    return projected_dto(request, service(request).state(cookie_token(request), context_id(request)))


@router.put(
    "/registration/profile", response_model=RegistrationStateResponse,
    operation_id="saveRegistrationProfile",
    responses={200: success(), **responses(401, 403, 409, 413, 415, 422, 503, 500)},
    openapi_extra=context_schema(True),
)
def save_registration_profile(
    request: Request, body: SaveProfileRequest
) -> RegistrationStateResponse:
    return projected_dto(request, service(request).save_profile(
        cookie_token(request), context_id(request), body.display_name
    ))


@router.delete(
    "/auth/session", response_model=HealthResponse,
    operation_id="revokeRegistrationSession",
    responses={200: success(cookie=True), **responses(403, 409, 422, 503, 500)},
    openapi_extra=context_schema(False, logout=True),
)
def revoke_registration_session(request: Request, response: Response) -> HealthResponse:
    if service(request).revoke(cookie_token(request), context_id(request)):
        clear_cookie(response)
    return HealthResponse(status="ok")
