from datetime import UTC, datetime

import pytest
from pydantic import SecretStr, ValidationError
from test_registration_domain import proof_fields, signed

from studgroup_api.application.registration import RegistrationService
from studgroup_api.config import Settings
from studgroup_api.domain.registration import (
    PILOT_CONSENT_VERSION,
    TEST_CONSENT_VERSION,
    RegistrationCode,
    RegistrationError,
)
from studgroup_api.staging_targets import (
    PG_CA,
    PG_HOST,
    PROJECT,
    YDB_DATABASE,
    YDB_ENDPOINT,
    YDB_KEY,
)


def approved(**changes):
    values = dict(
        environment="staging",
        database_url=SecretStr(
            f"postgresql+psycopg://postgres.{PROJECT}:synthetic@{PG_HOST}:5432/postgres?sslmode=verify-full"
        ),
        database_ca_file=PG_CA,
        ydb_endpoint=YDB_ENDPOINT,
        ydb_database=YDB_DATABASE,
        ydb_service_account_key_file=YDB_KEY,
        staging_identity_enabled=True,
        staging_allowed_telegram_ids="123456",
    )
    return Settings(**{**values, **changes})


def test_pilot_explicit_and_isolated(monkeypatch):
    for name in ("SG_YDB_ENDPOINT", "SG_YDB_DATABASE", "SG_YDB_ACCESS_TOKEN", "SG_YDB_CA_FILE"):
        monkeypatch.delenv(name, raising=False)
    assert approved().pilot_telegram_ids() == frozenset({123456})
    for changes in (
        {"staging_allowed_telegram_ids": ""},
        {"staging_allowed_telegram_ids": "123456,123456"},
        {"staging_allowed_telegram_ids": "0"},
        {"staging_identity_enabled": False},
        {"staging_initialize_schema": True},
        {"ydb_database": "/ru-central1/wrong/wrong"},
    ):
        with pytest.raises(ValidationError):
            approved(**changes)


class NoWrites:
    def run_transaction(self, *args, **kwargs):
        raise AssertionError("Invalid pilot request must not reach storage")


def test_pilot_rejects_nonmember_and_synthetic_consent():
    key = "123456:" + "a" * 40  # fixture only, no Bot API requests
    service = RegistrationService(NoWrites(), key, consent_version=PILOT_CONSENT_VERSION,
                                  allowed_ids=frozenset({123456}))
    raw = signed(proof_fields(123457, datetime.now(UTC)), key)
    with pytest.raises(RegistrationError) as error:
        service.authenticate(raw, PILOT_CONSENT_VERSION, True, None, None)
    assert error.value.code == RegistrationCode.INVALID_PROOF
    raw = signed(proof_fields(123456, datetime.now(UTC)), key)
    with pytest.raises(RegistrationError) as error:
        service.authenticate(raw, TEST_CONSENT_VERSION, True, None, None)
    assert error.value.code == RegistrationCode.CONSENT_REQUIRED
