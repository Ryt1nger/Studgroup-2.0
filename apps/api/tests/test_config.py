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
