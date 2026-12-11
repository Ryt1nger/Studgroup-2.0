from uuid import UUID

import pytest
from pydantic import SecretStr

from studgroup_api.config import Settings
from studgroup_api.main import create_app


def offline_settings() -> Settings:
    return Settings(
        environment="test",
        database_url=SecretStr("postgresql+psycopg://studgroup@127.0.0.1:1/studgroup_test"),
    )


@pytest.mark.anyio
async def test_liveness_and_unavailable_database(client_factory) -> None:
    async with client_factory(create_app(offline_settings())) as client:
        health = await client.get("/healthz", headers={"X-Request-ID": "untrusted"})
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}
        UUID(health.headers["X-Request-ID"])
        ready = await client.get("/readyz")
        assert ready.status_code == 503
        assert ready.json() == {
            "error": {
                "code": "dependency_unavailable",
                "message": "Database unavailable",
                "request_id": ready.headers["X-Request-ID"],
            }
        }
        assert ready.headers["X-Request-ID"] != health.headers["X-Request-ID"]


@pytest.mark.anyio
async def test_safe_errors_and_openapi(client_factory) -> None:
    app = create_app(offline_settings())

    @app.get("/test-only")
    def test_route(value: int) -> int:
        raise RuntimeError("sensitive-example")

    async with client_factory(app) as client:
        assert (await client.get("/openapi.json")).status_code == 200
        assert (await client.get("/docs")).status_code == 200
        for response, code, status in (
            (await client.get("/missing?secret=hidden"), "not_found", 404),
            (await client.post("/healthz"), "method_not_allowed", 405),
            (await client.get("/test-only?value=hidden"), "validation_error", 422),
            (await client.get("/test-only?value=1"), "internal_error", 500),
        ):
            assert response.status_code == status
            assert response.json()["error"]["code"] == code
            assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]
            assert "sensitive-example" not in response.text
            assert "hidden" not in response.text
