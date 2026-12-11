from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from studgroup_api.api.errors import error_response, request_id
from studgroup_api.api.routes import router
from studgroup_api.config import Settings
from studgroup_api.domain.health import DependencyUnavailable
from studgroup_api.observability import configure_logging, emit_event, emit_failure
from studgroup_api.storage.database import Database


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging()
        try:
            database = Database(settings if settings is not None else Settings())
        except Exception as exc:
            emit_failure("api.startup_failed", exc)
            raise RuntimeError("API startup failed; see diagnostic event") from None
        app.state.database = database
        emit_event("api.started")
        try:
            yield
        finally:
            try:
                database.close()
            except Exception as exc:
                emit_failure("api.shutdown_failed", exc)
                raise RuntimeError("API shutdown failed; see diagnostic event") from None
            emit_event("api.stopped")

    app = FastAPI(title="StudGroup API", version="0.1.0", lifespan=lifespan)
    app.include_router(router)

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
        try:
            response = await call_next(request)
        except Exception as exc:
            emit_failure("http.server_error", exc, request_id=request_id(request), status=500)
            # Do not serialize exception text or stack frames into public logs/responses.
            response = error_response(request, 500, "internal_error", "Internal server error")
        rid = request_id(request)
        response.headers["X-Request-ID"] = rid
        route = getattr(request.scope.get("route"), "path", None)
        emit_event(
            "http.request",
            request_id=rid,
            route=route if route in {"/healthz", "/readyz", "/docs", "/openapi.json", "/redoc"}
            else None,
            status=response.status_code,
            duration_ms=round((perf_counter() - started) * 1000, 2),
        )
        return response

    return app
