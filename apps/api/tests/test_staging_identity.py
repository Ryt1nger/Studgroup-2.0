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


def test_staging_client_keeps_the_telegram_allowlist():
    import base64
    import json
    from secrets import token_bytes

    keyring = SecretStr(json.dumps({"active_version": "v1", "keys": {
        "v1": base64.urlsafe_b64encode(token_bytes(32)).decode(),
    }}))
    settings = approved(staging_client_keyring=keyring)
    assert settings.staging_client
    with pytest.raises(ValidationError):
        approved(staging_client_keyring=keyring, staging_allowed_telegram_ids="")
    with pytest.raises(ValidationError):
        approved(staging_client_keyring=keyring, staging_identity_enabled=False)
    with pytest.raises(ValidationError):
        approved(staging_client_keyring=keyring, ydb_database="/other")


def test_release_only_upgrades_approved_db_and_never_steals_webhooks(monkeypatch):
    from unittest.mock import Mock

    from studgroup_api import staging_release as release
    from studgroup_api.adapters.telegram_live_config import TelegramLiveSettings
    from studgroup_api.staging_targets import PILOT_BOT

    settings = approved(staging_client_keyring=SecretStr(
        '{"active_version":"v1","keys":{"v1":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="}}'
    ))
    bot = TelegramLiveSettings(test_bot_enabled=True, bot_token=SecretStr("123:" + "t" * 36),
                               bot_username=PILOT_BOT, webhook_secret=SecretStr("x" * 40))
    store, telegram = Mock(), Mock()
    monkeypatch.setattr(release, "TelegramBotAPI", Mock())
    migrate_pg = Mock()
    monkeypatch.setattr(release, "migrate_postgres", migrate_pg)
    monkeypatch.setattr(release, "YdbStore", Mock(return_value=store))
    monkeypatch.setattr(release, "telegram", telegram)
    telegram.return_value = {"url": "https://other.invalid/webhook"}
    with pytest.raises(RuntimeError, match="Another webhook"):
        release.release(settings, bot)
    store.migrate.assert_not_called()
    migrate_pg.assert_not_called()
    telegram.reset_mock()
    telegram.side_effect = [{"url": ""}, True, {"url": release.URL, "allowed_updates": release.ALLOWED_UPDATES}]
    store.run_native.side_effect = [5, 9]
    release.release(settings, bot)
    store.migrate.assert_called_once_with(through=9)
    migrate_pg.assert_called_once_with(settings)
    assert telegram.call_args_list[1].args[2]["drop_pending_updates"] is False


def test_owner_only_restricts_existing_allowlist(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "123")
    keyring = SecretStr('{"active_version":"v1","keys":{"v1":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="}}')
    settings = approved(staging_client_keyring=keyring, staging_owner_only=True,
                        staging_allowed_telegram_ids="123,456")
    assert settings.pilot_telegram_ids() == frozenset({123})
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "789")
    with pytest.raises(ValidationError):
        approved(staging_client_keyring=keyring, staging_owner_only=True,
                 staging_allowed_telegram_ids="123,456")


def test_vps_origin_is_explicit_and_owner_only(monkeypatch):
    from studgroup_api.staging_targets import PILOT_ORIGIN, VPS_PILOT_ORIGIN, pilot_origin

    with pytest.raises(ValidationError):
        approved(staging_vps_enabled=True)
    monkeypatch.setenv("SG_STAGING_VPS_ENABLED", "true")
    monkeypatch.setenv("SG_ENVIRONMENT", "staging")
    monkeypatch.delenv("SG_STAGING_OWNER_ONLY", raising=False)
    assert pilot_origin() == PILOT_ORIGIN
    monkeypatch.setenv("SG_STAGING_OWNER_ONLY", "true")
    assert pilot_origin() == VPS_PILOT_ORIGIN
    assert pilot_origin(False) == PILOT_ORIGIN


def test_vps_cutover_does_not_replace_unrelated_webhook(monkeypatch):
    from unittest.mock import Mock

    from studgroup_api import staging_vps_cutover as vps
    from studgroup_api.adapters.admin_diagnostics import Config

    api = Mock(return_value={"url": "https://unknown.invalid"})
    monkeypatch.setattr(vps, "telegram", api)
    with pytest.raises(RuntimeError, match="Unexpected existing webhook"):
        vps.switch(Mock(), Config("123:" + "a" * 30, 456))
    assert api.call_count == 1
    api.reset_mock()
    api.side_effect = [{"url": vps.OLD_WEBHOOK}, True,
                       {"type": "web_app", "web_app": {"url": vps.VPS_PILOT_ORIGIN + "/"}}, True,
                       {"url": vps.NEW_WEBHOOK, "allowed_updates": vps.ALLOWED_UPDATES}]
    vps.switch(Mock(), Config("123:" + "a" * 30, 456))
    assert api.call_args_list[1].args[2]["chat_id"] == 456
    assert api.call_args_list[3].args[2]["drop_pending_updates"] is False


def test_vps_explicit_retry_is_only_current_unmaterialized_failed_task(monkeypatch):
    from unittest.mock import Mock
    from uuid import uuid4

    from studgroup_api import staging_vps_cutover as vps
    from studgroup_api.domain.bootstrap import PersonalTask

    uid, gid = uuid4(), uuid4()
    now = datetime.now(UTC)
    task = PersonalTask(uid, gid, "ranepa", 1, 2)
    row = dict(user_id=str(uid), group_id=str(gid), institution_id="ranepa",
               selection_version=1, account_revision=2, status="failed", error_code="captcha_unavailable",
               data_revision="", verification_revision="", enrollment_revision="")
    repo = Mock()
    repo.notices = []
    monkeypatch.setattr(vps, "current_task", lambda *args: task)
    update = Mock()
    monkeypatch.setattr(vps, "update_job", update)
    for changes in ({"status": "running"}, {"status": "succeeded"}, {"account_revision": 1},
                    {"error_code": "credentials_rejected"}, {"error_code": "captcha_widget_unsupported"},
                    {"verification_revision": "verified"}, {"data_revision": "saved"}):
        repo.one.side_effect = lambda table, key, changes=changes: {**row, **changes} if table == vps.TABLE else None
        assert not vps.retry_personal(repo, uid, now)
    repo.one.side_effect = lambda table, key: row if table == vps.TABLE else {"exists": True}
    assert not vps.retry_personal(repo, uid, now)
    update.assert_not_called()
    repo.one.side_effect = lambda table, key: row if table == vps.TABLE else None
    assert vps.retry_personal(repo, uid, now)
    update.assert_called_once_with(repo, uid, status="queued", stage="waiting", attempts=0, error_code="",
                                  lease_token="", available_at=now, lease_until=now, updated_at=now)
    assert len(repo.notices) == 1
