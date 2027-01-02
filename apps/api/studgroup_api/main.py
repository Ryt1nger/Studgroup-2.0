from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from time import perf_counter
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException
from starlette.types import Scope

from studgroup_api.adapters.admin_diagnostics import flush
from studgroup_api.adapters.ranepa_registration import PageFactory
from studgroup_api.adapters.synthetic_telegram_connection import SyntheticTelegram
from studgroup_api.adapters.telegram_bot_api import TelegramBotAPI
from studgroup_api.adapters.telegram_live_config import TelegramLiveSettings
from studgroup_api.adapters.telegram_updates import TelegramUpdateHandler
from studgroup_api.adapters.university_account_crypto import (
    ClientKeyProvider,
    EnvelopeCipher,
    SyntheticKeyProvider,
)
from studgroup_api.api.academic_group import router as academic_group_router
from studgroup_api.api.bootstrap import router as bootstrap_router
from studgroup_api.api.errors import error_response, request_id
from studgroup_api.api.registration import (
    REGISTRATION_PATHS,
    registration_error_response,
)
from studgroup_api.api.registration import router as registration_router
from studgroup_api.api.routes import router
from studgroup_api.api.telegram_connection import router as telegram_connection_router
from studgroup_api.api.university_account import router as university_account_router
from studgroup_api.application.registration import RegistrationService
from studgroup_api.config import Settings
from studgroup_api.domain.health import DependencyUnavailable
from studgroup_api.domain.registration import RegistrationError
from studgroup_api.manual.routes import router as manual_router
from studgroup_api.observability import configure_logging, emit_event, emit_failure
from studgroup_api.onboarding_boundary import OnboardingBoundary
from studgroup_api.onboarding_boundary import router as onboarding_router
from studgroup_api.staging_targets import PILOT_BOT
from studgroup_api.storage.database import Database
from studgroup_api.storage.telegram_connection_pg import PostgresTelegramGroups
from studgroup_api.storage.ydb import YdbStore
from studgroup_api.storage.ydb_repository import YdbRepository
from studgroup_api.telegram_connection_boundary import SyntheticConnectionBoundary


def application_path(scope: Scope) -> str:
    """Match the path relative to the ASGI router, including nested mounts."""
    path: str = scope["path"]
    root: str = scope.get("root_path", "").rstrip("/")
    if root and (path == root or path.startswith(root + "/")):
        return path[len(root):] or "/"
    return path


class StudGroupAPI(FastAPI):
    def openapi(self) -> dict[str, Any]:
        schema = super().openapi()
        schema.setdefault("components", {}).setdefault("securitySchemes", {})[
            "RegistrationCookie"
        ] = {"type": "apiKey", "in": "cookie", "name": "__Host-sg_registration"}
        return schema


def create_app(
    settings: Settings | None = None, *, ranepa_test_page: PageFactory | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging()
        try:
            resolved_settings = settings if settings is not None else Settings()
            live = None
            client_bot = None
            if resolved_settings.registration_client_origin:
                client_bot = TelegramBotAPI(TelegramLiveSettings(
                    client_bot_enabled=True, test_bot_enabled=False,
                    bot_token=resolved_settings.registration_client_bot_token,
                    bot_username=resolved_settings.registration_client_bot_username,
                    webhook_secret=resolved_settings.registration_client_webhook_secret,
                ))
                client_bot.verify_identity(startup=True)
            if resolved_settings.staging_identity_enabled:
                live = TelegramLiveSettings()
                if not live.test_bot_enabled or live.username().lower() != PILOT_BOT:
                    raise RuntimeError("Dedicated pilot bot unavailable")
                staging_bot = TelegramBotAPI(live)
                staging_bot.verify_identity(startup=True)
                if resolved_settings.staging_client:
                    client_bot = staging_bot
            lk_keyring = resolved_settings.registration_test_lk_keyring
            cipher = (
                EnvelopeCipher(SyntheticKeyProvider(
                    lk_keyring.get_secret_value() if lk_keyring is not None else None,
                    environment=resolved_settings.environment,
                ))
                if resolved_settings.environment == "test" and resolved_settings.registration_test_enabled
                else None
            )
            if resolved_settings.registration_client_origin or resolved_settings.staging_client:
                client_keys = resolved_settings.registration_client_lk_keyring or resolved_settings.staging_client_keyring
                if client_keys is None or ranepa_test_page is not None:
                    raise RuntimeError("Client LK configuration unavailable")
                cipher = EnvelopeCipher(ClientKeyProvider(client_keys.get_secret_value(), environment=resolved_settings.environment))
            database = Database(resolved_settings)
            try:
                user_store = YdbStore(resolved_settings)
            except Exception:
                database.close()
                raise
        except Exception as exc:
            emit_failure("api.startup_failed", exc)
            flush()
            raise RuntimeError("API startup failed; see diagnostic event") from None
        app.state.database = database
        app.state.registration_store = user_store
        app.state.settings = resolved_settings
        app.state.university_account_cipher = cipher
        app.state.ranepa_test_page = ranepa_test_page
        app.state.pilot_telegram_config = live
        app.state.telegram_connection_factory = None
        app.state.onboarding_updates = None
        app.state.onboarding_boundary = None
        if client_bot is not None:
            def now() -> datetime:
                return datetime.now(UTC)
            client_auth = RegistrationService(
                user_store, client_bot.config.token(), consent_version=None,
                allowed_ids=resolved_settings.pilot_telegram_ids() if resolved_settings.staging_client else None,
            )
            private_chat = OnboardingBoundary(
                client_auth, client_bot, PostgresTelegramGroups(database, now),
                promotion_allowed=resolved_settings.pilot_telegram_ids()
                if resolved_settings.staging_client and resolved_settings.staging_collection_enabled
                else frozenset(),
            )
            app.state.onboarding_boundary = private_chat
            app.state.telegram_connection_factory = private_chat.for_request
            app.state.onboarding_updates = TelegramUpdateHandler(client_bot.config, private_chat, now)
        key = resolved_settings.registration_test_signing_key
        if resolved_settings.environment == "test" and resolved_settings.registration_test_enabled and key is not None:
            registration = RegistrationService(user_store, key.get_secret_value())
            def clock() -> datetime:
                return datetime.now(UTC)
            telegram = SyntheticTelegram()
            boundary = SyntheticConnectionBoundary(
                user_store, PostgresTelegramGroups(database, clock), telegram,
                registration.require_active_group, YdbRepository.get_group_selection,
                clock, enabled=True,
            )
            app.state.telegram_connection_boundary = boundary
            app.state.synthetic_telegram = telegram
            app.state.telegram_connection_factory = boundary.for_request
        emit_event("api.started")
        try:
            yield
        finally:
            try:
                try:
                    user_store.close()
                finally:
                    database.close()
            except Exception as exc:
                emit_failure("api.shutdown_failed", exc)
                raise RuntimeError("API shutdown failed; see diagnostic event") from None
            emit_event("api.stopped")

    app = StudGroupAPI(title="StudGroup API", version="0.1.0", lifespan=lifespan)
    app.include_router(router)
    app.include_router(registration_router)
    app.include_router(academic_group_router)
    app.include_router(university_account_router)
    app.include_router(telegram_connection_router)
    app.include_router(onboarding_router)
    app.include_router(manual_router)
    app.include_router(bootstrap_router)

    @app.exception_handler(RegistrationError)
    async def registration_failure(request: Request, exc: RegistrationError) -> JSONResponse:
        return registration_error_response(request, exc)

    @app.exception_handler(DependencyUnavailable)
    async def unavailable(request: Request, exc: DependencyUnavailable) -> JSONResponse:
        emit_failure("http.server_error", exc, request_id=request_id(request), status=503)
        return error_response(request, 503, "dependency_unavailable", "Database unavailable")

    @app.exception_handler(RequestValidationError)
    async def validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        return error_response(request, 422, "validation_error", "Invalid request")

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        code, message = {
            404: ("not_found", "Resource not found"),
            405: ("method_not_allowed", "Method not allowed"),
        }.get(exc.status_code, ("http_error", "Request failed"))
        if exc.status_code >= 500:
            emit_failure("http.server_error", exc, request_id=request_id(request), status=exc.status_code)
        headers = {
            key: value
            for key, value in (exc.headers or {}).items()
            if key.lower() == "allow"
        }
        return error_response(request, exc.status_code, code, message, headers)

    @app.middleware("http")
    async def observe(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # Trust no client-supplied correlation identifier; issue a fresh UUID.
        request.state.request_id = str(uuid4())
        started = perf_counter()
        path = application_path(request.scope)
        registration_path = path.rstrip("/") in REGISTRATION_PATHS
        response: Response
        try:
            if registration_path and path not in REGISTRATION_PATHS:
                # Do not redirect registration URLs or reflect their query strings.
                response = error_response(request, 404, "not_found", "Resource not found")
            else:
                response = await call_next(request)
        except Exception as exc:
            emit_failure("http.server_error", exc, request_id=request_id(request), status=500)
            # Do not serialize exception text or stack frames into public logs/responses.
            response = error_response(request, 500, "internal_error", "Internal server error")
        rid = request_id(request)
        response.headers["X-Request-ID"] = rid
        if registration_path:
            response.headers["Cache-Control"] = "no-store"
        route = getattr(request.scope.get("route"), "path", None)
        # Rejected aliases never reach the router; log only their allowlisted canonical name.
        if registration_path:
            route = path.rstrip("/")
        emit_event(
            "http.request",
            request_id=rid,
            route=route if route in REGISTRATION_PATHS | {"/healthz", "/readyz", "/docs", "/openapi.json", "/redoc"}
            else None,
            status=response.status_code,
            duration_ms=round((perf_counter() - started) * 1000, 2),
        )
        return response

    return app
