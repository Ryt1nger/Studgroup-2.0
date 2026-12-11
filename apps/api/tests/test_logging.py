import json
import logging
from io import StringIO

import pytest
from fastapi import HTTPException, Request
from pydantic import SecretStr
from sqlalchemy.exc import OperationalError

from studgroup_api.config import Settings
from studgroup_api.main import create_app
from studgroup_api.observability import LOGGER


@pytest.fixture
def captured_events(monkeypatch: pytest.MonkeyPatch):
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(message)s"))
    monkeypatch.setattr(LOGGER, "handlers", [handler])
    return stream


@pytest.mark.anyio
async def test_no_private_request_data_in_logs(client_factory, captured_events, caplog) -> None:
    # Capture server-side INFO and above; HTTPX is the external test client,
    # whose own request URL logs are not part of the application logging path.
    caplog.set_level(logging.INFO)
    caplog.set_level(logging.WARNING, logger="httpx")
    # Synthetic sentinels, never real credentials or user data.
    private = {
        "path": "synthetic-private-path",
        "query": "synthetic-private-query",
        "body": "synthetic-private-body",
        "auth": "synthetic-private-auth",
        "cookie": "synthetic-private-cookie",
        "rid": "synthetic-private-client-id",
        "exception": "synthetic-private-exception",
        "dsn": "synthetic-private-db-password",
        "sql": "synthetic-private-sql-parameter",
    }
    settings = Settings(
        environment="test",
        database_url=SecretStr(
            f"postgresql+psycopg://studgroup:{private['dsn']}@127.0.0.1:1/studgroup_test"
        ),
    )
    app = create_app(settings)

    @app.post("/probe/{item}")
    async def probe(item: str, request: Request) -> None:
        body = await request.body()
        if item == "http-error":
            raise HTTPException(500, detail=private["exception"])
        if item == "database-error":
            raise OperationalError("SELECT :private", {"private": private["sql"]},
                                   RuntimeError(private["dsn"]))
        raise RuntimeError(f"{item} {body!r} {request.headers!r} {private['exception']}")

    @app.get("/validate")
    async def validate(value: int) -> int:
        return value

    headers = {
        "Authorization": f"Bearer {private['auth']}",
        "Cookie": f"session={private['cookie']}",
        "X-Request-ID": private["rid"],
    }
    async with client_factory(app) as client:
        failed = await client.post(
            f"/probe/{private['path']}?query={private['query']}",
            headers=headers,
            json={"name": private["body"]},
        )
        database = await client.post("/probe/database-error", headers=headers)
        handled = await client.post("/probe/http-error", headers=headers)
        invalid = await client.get(f"/validate?value={private['query']}", headers=headers)
        missing = await client.get(f"/{private['path']}", headers=headers)
        unavailable = await client.get("/readyz", headers=headers)
        assert [r.status_code for r in (failed, database, handled, invalid, missing, unavailable)] == [
            500, 500, 500, 422, 404, 503,
        ]
    for name in ("sqlalchemy", "psycopg", "uvicorn.access"):
        assert not logging.getLogger(name).isEnabledFor(logging.CRITICAL)
    events = [json.loads(line) for line in captured_events.getvalue().splitlines()]
    failures = [event for event in events if event["event"] == "http.server_error"]
    assert {event["error_kind"] for event in failures} >= {
        "runtime_error", "database_error", "unexpected", "dependency_unavailable",
    }
    assert len(failures) == 4
    for response in (failed, database, handled, unavailable):
        rid = response.headers["X-Request-ID"]
        assert response.json()["error"]["request_id"] == rid
        assert any(e["request_id"] == rid and e["status"] == response.status_code for e in failures)
    assert any(e["error_site"].startswith("studgroup_api.") for e in failures if e["error_site"])
    combined = captured_events.getvalue() + caplog.text
    for response in (failed, database, handled, invalid, missing, unavailable):
        combined += response.text
    for sentinel in private.values():
        assert sentinel not in combined


@pytest.mark.anyio
async def test_startup_error_is_sanitized(monkeypatch, captured_events, caplog) -> None:
    sentinel = "synthetic-private-startup-value"

    def broken_database(*args, **kwargs):
        raise RuntimeError(sentinel)

    monkeypatch.setattr("studgroup_api.main.Database", broken_database)
    settings = Settings(
        environment="test",
        database_url=SecretStr("postgresql+psycopg://studgroup@localhost/studgroup_test"),
    )
    app = create_app(settings)
    with pytest.raises(RuntimeError, match="API startup failed") as error:
        async with app.router.lifespan_context(app):
            pytest.fail("Startup should fail")
    assert error.value.__suppress_context__
    events = [json.loads(line) for line in captured_events.getvalue().splitlines()]
    assert any(e["event"] == "api.startup_failed" and e["error_kind"] == "runtime_error" for e in events)
    assert sentinel not in captured_events.getvalue() + caplog.text + str(error.value)
