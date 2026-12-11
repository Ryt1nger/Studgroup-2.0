from uuid import UUID

from fastapi.testclient import TestClient
from pydantic import SecretStr

from studgroup_api.config import Settings
from studgroup_api.main import create_app


def offline_settings() -> Settings:
    return Settings(
        environment="test",
        database_url=SecretStr("postgresql+psycopg://studgroup@127.0.0.1:1/studgroup_test"),
    )


def test_liveness_and_unavailable_database() -> None:
    with TestClient(create_app(offline_settings())) as client:
        health = client.get("/healthz", headers={"X-Request-ID": "untrusted"})
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}
        UUID(health.headers["X-Request-ID"])
        ready = client.get("/readyz")
        assert ready.status_code == 503
        assert ready.json() == {
            "error": {
                "code": "dependency_unavailable",
                "message": "Database unavailable",
                "request_id": ready.headers["X-Request-ID"],
            }
        }
        assert ready.headers["X-Request-ID"] != health.headers["X-Request-ID"]


def test_safe_errors_and_openapi() -> None:
    app = create_app(offline_settings())

    @app.get("/test-only")
    def test_route(value: int) -> int:
        raise RuntimeError("sensitive-example")

    with TestClient(app) as client:
        assert client.get("/openapi.json").status_code == 200
        assert client.get("/docs").status_code == 200
        for response, code, status in (
            (client.get("/missing?secret=hidden"), "not_found", 404),
            (client.post("/healthz"), "method_not_allowed", 405),
            (client.get("/test-only?value=hidden"), "validation_error", 422),
            (client.get("/test-only?value=1"), "internal_error", 500),
        ):
            assert response.status_code == status
            assert response.json()["error"]["code"] == code
            assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]
            assert "sensitive-example" not in response.text
            assert "hidden" not in response.text
