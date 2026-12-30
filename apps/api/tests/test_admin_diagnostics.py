from unittest.mock import Mock
from uuid import uuid4

import pytest

from studgroup_api.adapters.admin_diagnostics import (
    Code,
    Config,
    Notice,
    Publisher,
    current_run,
    job_run,
)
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
    run = uuid4()
    publisher._send(Notice(Code.LK_ACTION_REQUIRED, run=run, error_kind="action_required"))
    text = calls[-1][1]["text"]
    assert str(run) in text and "WARNING" not in text and "ручное подтверждение" in text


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
    runs = {call.kwargs["run"] for call in notices.call_args_list}
    assert len(runs) == 1
    lost = [call for call in notices.call_args_list if call.args[0] == Code(f"{prefix}_LEASE_LOST")]
    not_saved = [call for call in notices.call_args_list if call.args[0] == Code(f"{prefix}_RESULT_NOT_SAVED")]
    if outcome.startswith("stale"):
        assert final == []
        assert len(lost) == int(outcome == "stale_fail")
        assert len(not_saved) == int(outcome == "stale_save")
    else:
        assert not lost and not not_saved
        suffix = {"saved": "SAVED", "retry": "RETRY_WAIT", "failed": "FAILED"}[outcome]
        assert len(final) == 1
        assert final[0].args[0] == Code(f"{prefix}_{suffix}")
        assert final[0].kwargs["count"] == attempts
        assert final[0].kwargs["duration_ms"] >= 0


def test_job_correlation_is_nested_and_reset(monkeypatch):
    import studgroup_api.adapters.admin_diagnostics as module

    publisher = Mock()
    monkeypatch.setattr(module, "_publisher", publisher)
    outer, inner = uuid4(), uuid4()
    with job_run(outer):
        assert current_run() == outer
        module.publish(Code.LK_PAGE_OPEN)
        with job_run(inner):
            assert current_run() == inner
            module.publish(Code.LK_FORM_FOUND)
        assert current_run() == outer
        module.publish(Code.LK_FORM_SUBMITTED)
    module.publish(Code.WORKER_STOPPED)
    assert [call.args[0].run for call in publisher.enqueue.call_args_list] == [outer, inner, outer, None]
    assert current_run() not in {outer, inner}


def test_every_event_and_reason_has_a_safe_russian_explanation():
    import re

    from studgroup_api.adapters.admin_diagnostics import ERROR_KINDS, MESSAGES, REASONS

    assert set(MESSAGES) == set(Code)
    assert set(REASONS) == ERROR_KINDS
    for code in Code:
        for reason in ERROR_KINDS:
            text = Notice(code, count=2, duration_ms=15, error_kind=reason).render()
            assert all(re.search("[а-яА-ЯёЁ]", line) for line in text.splitlines()[:3])
            assert REASONS[reason] in text and reason not in text and code.value not in text
            assert "15 мс" in text
