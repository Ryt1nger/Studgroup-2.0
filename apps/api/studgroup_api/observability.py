import json
import logging
from datetime import UTC, datetime
from typing import Literal

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from studgroup_api.adapters.admin_diagnostics import configure, publish_system
from studgroup_api.domain.health import DependencyUnavailable

LOGGER = logging.getLogger("studgroup")

FailureEvent = Literal["http.server_error", "api.startup_failed", "api.shutdown_failed", "worker.bootstrap_dependency"]


def configure_logging() -> None:
    if not LOGGER.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)
    LOGGER.propagate = False
    configure()
    # Driver/pool diagnostics and raw access URLs are not safe to emit verbatim.
    for name in ("sqlalchemy", "psycopg", "uvicorn.access", "ydb", "grpc"):
        logging.getLogger(name).setLevel(logging.CRITICAL + 1)


def emit_event(
    event: str,
    *,
    request_id: str | None = None,
    route: str | None = None,
    status: int | None = None,
    duration_ms: float | None = None,
    error_kind: str | None = None,
    error_site: str | None = None,
    level: int = logging.INFO,
) -> None:
    # Explicit allowlist: never accept request bodies, raw URLs, headers or exception text.
    LOGGER.log(
        level,
        json.dumps(
            {
                "timestamp": datetime.now(UTC).isoformat(),
                "event": event,
                "request_id": request_id,
                "route": route,
                "status": status,
                "duration_ms": duration_ms,
                "error_kind": error_kind,
                "error_site": error_site,
            },
            separators=(",", ":"),
        ),
    )
    publish_system(event, error_kind)


def emit_failure(
    event: FailureEvent,
    exc: Exception,
    *,
    request_id: str | None = None,
    status: int | None = None,
) -> None:
    # Fixed categories, not exception messages, arbitrary class names or arguments.
    kind = "unexpected"
    if isinstance(exc, DependencyUnavailable):
        category = getattr(exc, "category", None)
        kind = category if category in {"ydb_overloaded", "ydb_timeout", "ydb_unauthorized", "ydb_session", "ydb_connection", "ydb_unknown"} else "dependency_unavailable"
    elif isinstance(exc, SQLAlchemyError):
        kind = "database_error"
    elif isinstance(exc, ValidationError):
        kind = "configuration_error"
    elif isinstance(exc, TimeoutError):
        kind = "timeout"
    elif isinstance(exc, RuntimeError):
        kind = "runtime_error"

    # Only the innermost application code location. No filenames, source lines,
    # stack dump, frame locals, exception chaining, or third-party frames.
    site = None
    trace = exc.__traceback__
    while trace is not None:
        frame = trace.tb_frame
        module = frame.f_globals.get("__name__")
        if isinstance(module, str) and module.startswith("studgroup_api."):
            site = f"{module}:{frame.f_code.co_name}:{trace.tb_lineno}"
        trace = trace.tb_next
    emit_event(
        event,
        request_id=request_id,
        status=status,
        error_kind=kind,
        error_site=site,
        level=logging.ERROR,
    )
