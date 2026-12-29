from uuid import uuid4

import pytest

from studgroup_api.adapters.admin_diagnostics import Code, Config, Notice, Publisher


def test_private_message_accepts_only_fixed_fields():
    run = uuid4()
    message = Notice(Code.LK_ACTION_REQUIRED, run=run, error_kind="action_required").render()
    assert "WARNING" in message and str(run) in message
    with pytest.raises(ValueError):
        Notice(Code.LK_AUTH_FAILED, error_kind="synthetic-secret")
    with pytest.raises(ValueError):
        Notice("synthetic-secret")


def test_disabled_and_wrong_environment_never_create_config(monkeypatch):
    monkeypatch.delenv("SG_DIAGNOSTICS_ENABLED", raising=False)
    assert Config.from_env() is None
    monkeypatch.setenv("SG_DIAGNOSTICS_ENABLED", "true")
    monkeypatch.setenv("SG_ENVIRONMENT", "production")
    with pytest.raises(ValueError):
        Config.from_env()


def test_bot_verification_and_fixed_admin(monkeypatch):
    import studgroup_api.adapters.admin_diagnostics as module

    calls = []
    config = Config("123:" + "a" * 30, 456)

    def fake_post(cfg, method, fields):
        assert cfg is config
        calls.append((method, fields))
        return {"result": {"id": 123, "is_bot": True, "username": "stgp_bot"}}

    monkeypatch.setattr(module, "post", fake_post)
    publisher = Publisher(config)
    publisher._send(Notice(Code.API_STARTED))
    assert [name for name, _ in calls] == ["getMe", "sendMessage"]
    assert calls[-1][1]["chat_id"] == 456
    assert config.token not in calls[-1][1]["text"]
