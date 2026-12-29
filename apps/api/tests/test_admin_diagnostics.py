from unittest.mock import Mock
from uuid import uuid4

import pytest

from studgroup_api.adapters.admin_diagnostics import Code, Config, Notice, Publisher
from studgroup_api.application import bootstrap_worker
from studgroup_api.domain.bootstrap import (
    MAX_ATTEMPTS,
    BootstrapFailure,
    PersonalLease,
    PersonalResult,
    PersonalTask,
    PublicLease,
    PublicResult,
    PublicTask,
)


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


@pytest.mark.parametrize("kind", ["personal", "public"])
@pytest.mark.parametrize("outcome", ["saved", "stale_save", "retry", "failed", "stale_fail"])
def test_worker_notices_follow_committed_transitions(monkeypatch, kind, outcome):
    group_id = uuid4()
    attempts = MAX_ATTEMPTS if outcome == "failed" else 1
    public = Mock()
    personal = Mock()
    adapters = Mock()
    public.claim.return_value = None
    personal.claim.return_value = None
    if kind == "personal":
        queue = personal
        task = PersonalTask(uuid4(), group_id, "ranepa", 1, 1)
        queue.claim.return_value = PersonalLease(task, uuid4(), attempts)
        adapter = adapters.personal
        adapter.return_value = PersonalResult("data", "verified", "enrolled", group_id, True, True, True)
        prefix = "PERSONAL_DATA"
    else:
        queue = public
        task = PublicTask(group_id, "ranepa", "TEST")
        queue.claim.return_value = PublicLease(task, uuid4(), attempts)
        adapter = adapters.public
        adapter.return_value = PublicResult("data")
        prefix = "PUBLIC_SCHEDULE"
    queue.persisting.return_value = True
    queue.succeed.return_value = outcome == "saved"
    queue.fail.return_value = outcome != "stale_fail"
    if outcome in {"retry", "failed", "stale_fail"}:
        adapter.side_effect = BootstrapFailure("source_unavailable")
    notices = Mock()
    monkeypatch.setattr(bootstrap_worker, "publish", notices)
    worker = bootstrap_worker.BootstrapWorker(public, personal, adapters)
    assert worker.run_once()
    final = [
        call for call in notices.call_args_list
        if call.args[0].value in {f"{prefix}_SAVED", f"{prefix}_FAILED", f"{prefix}_RETRY_WAIT"}
    ]
    if outcome.startswith("stale"):
        assert final == []
    else:
        suffix = {"saved": "SAVED", "retry": "RETRY_WAIT", "failed": "FAILED"}[outcome]
        assert len(final) == 1
        assert final[0].args[0] == Code(f"{prefix}_{suffix}")
        assert final[0].kwargs["count"] == attempts
        assert final[0].kwargs["duration_ms"] >= 0
