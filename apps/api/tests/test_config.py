import pytest
from pydantic import SecretStr, ValidationError

from studgroup_api.config import Settings


def test_local_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SG_ENVIRONMENT", "test")
    monkeypatch.setenv("SG_DATABASE_URL", "postgresql+psycopg://studgroup@localhost/studgroup_test")
    settings = Settings()
    assert settings.environment == "test"
    assert "studgroup_test" not in repr(settings.database_url)


@pytest.mark.parametrize(
    "dsn",
    [
        "sqlite:///local.db",
        "postgresql+psycopg://studgroup@remote.invalid/studgroup_test",
        "postgresql+psycopg://studgroup@localhost/other_db",
        "postgresql+psycopg://studgroup@localhost/studgroup_test?host=remote.invalid",
    ],
)
def test_reject_unsafe_test_database(dsn: str) -> None:
    with pytest.raises(ValidationError):
        Settings(environment="test", database_url=SecretStr(dsn))


def test_require_tls_for_nonlocal() -> None:
    with pytest.raises(ValidationError):
        Settings(
            environment="production",
            database_url=SecretStr("postgresql+psycopg://studgroup@remote.invalid/studgroup"),
        )


@pytest.mark.parametrize("endpoint,database", [
    ("grpc://remote.invalid:2136", "/local"),
    ("grpcs://localhost:2136", "/local"),
    ("grpc://localhost:2136", "/other"),
    ("grpc://user@localhost:2136", "/local"),
    ("grpc://localhost:2136?token=forbidden", "/local"),
    ("grpc://localhost:2136/path", "/local"),
    ("grpc://localhost", "/local"),
])
def test_reject_unsafe_ydb_configuration(endpoint, database):
    with pytest.raises(ValidationError):
        Settings(
            environment="test",
            database_url=SecretStr("postgresql+psycopg://studgroup@localhost/studgroup_test"),
            ydb_endpoint=endpoint, ydb_database=database,
        )


def test_ydb_local_rejects_cloud_credentials():
    with pytest.raises(ValidationError):
        Settings(
            environment="test",
            database_url=SecretStr("postgresql+psycopg://studgroup@localhost/studgroup_test"),
            ydb_endpoint="grpc://localhost:2136", ydb_database="/local",
            ydb_access_token=SecretStr("synthetic-not-a-real-credential"),
        )
