import json
import logging
from datetime import UTC, datetime

LOGGER = logging.getLogger("studgroup")


def configure_logging() -> None:
    if not LOGGER.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)
    LOGGER.propagate = False
    # Driver/pool diagnostics are not safe to emit verbatim.
    logging.getLogger("sqlalchemy").setLevel(logging.CRITICAL + 1)


def emit_event(
    event: str,
    *,
    request_id: str | None = None,
    route: str | None = None,
    status: int | None = None,
    duration_ms: float | None = None,
) -> None:
    # Explicit allowlist: never accept request bodies, raw URLs, headers or exception text.
    LOGGER.info(
        json.dumps(
            {
                "timestamp": datetime.now(UTC).isoformat(),
                "event": event,
                "request_id": request_id,
                "route": route,
                "status": status,
                "duration_ms": duration_ms,
            },
            separators=(",", ":"),
        )
    )
