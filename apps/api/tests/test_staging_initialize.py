import pytest
from pydantic import SecretStr

from studgroup_api.config import Settings
from studgroup_api.staging_initialize import guard
from studgroup_api.staging_targets import (
    PG_CA,
    PG_HOST,
    PROJECT,
    YDB_DATABASE,
    YDB_ENDPOINT,
    YDB_KEY,
)


def settings(**overrides):
    args = {
        "environment": "staging",
        "database_url": SecretStr(
            f"postgresql+psycopg://postgres.{PROJECT}:synthetic@{PG_HOST}:5432/postgres?sslmode=verify-full"
        ),
        "database_ca_file": PG_CA,
        "ydb_endpoint": YDB_ENDPOINT,
        "ydb_database": YDB_DATABASE,
        "ydb_service_account_key_file": YDB_KEY,
        "staging_initialize_schema": True,
    }
    return Settings(**{**args, **overrides})


def test_only_approved_staging_pair(monkeypatch):
    for name in ("SG_YDB_ENDPOINT", "SG_YDB_DATABASE", "SG_YDB_ACCESS_TOKEN", "SG_YDB_CA_FILE"):
        monkeypatch.delenv(name, raising=False)
    guard(settings())
    for overrides in (
        {"staging_initialize_schema": False},
        {"ydb_database": "/ru-central1/another/another"},
        {"database_url": SecretStr(
            f"postgresql+psycopg://postgres.wrong:synthetic@{PG_HOST}:5432/postgres?sslmode=verify-full"
        )},
        {"database_ca_file": "/etc/secrets/other.crt"},
    ):
        with pytest.raises(RuntimeError, match="target not approved"):
            guard(settings(**overrides))
