import json
from unittest.mock import Mock
from uuid import uuid4

import pytest

from studgroup_api.adapters import owner_report
from studgroup_api.adapters.admin_diagnostics import Config
from studgroup_api.domain.bootstrap import PublicResult, PublicTask


def test_reports_are_private_and_only_sent_for_authorized_owner(monkeypatch):
    cfg = Config("123:" + "a" * 30, 456)
    send = Mock()
    monkeypatch.setattr(owner_report, "send_document", send)
    task = PublicTask(uuid4(), "ranepa", "demo")
    result = PublicResult("rev", json.dumps({"lessons": [{"subject": "Math", "sdo": "secret-link"}]}))
    reports = owner_report.OwnerReports(cfg, public_allowed=lambda _: False, personal_allowed=lambda _: False)
    reports.public(task, result)
    send.assert_not_called()
    reports = owner_report.OwnerReports(cfg, public_allowed=lambda _: True, personal_allowed=lambda _: False)
    reports.public(task, result)
    send.assert_called_once_with(cfg, "public-schedule.json", {"lessons": [{"subject": "Math"}]})


def test_actual_document_request_is_protected_and_bot_identity_verified(monkeypatch):
    cfg = Config("123:" + "a" * 30, 456)
    monkeypatch.setattr(owner_report, "post", lambda *_: {"result": {"id": 123, "is_bot": True, "username": "stgp_bot"}})
    conn = Mock()
    conn.getresponse.return_value.status = 200
    conn.getresponse.return_value.read.return_value = b'{"ok":true,"result":{"chat":{"id":456,"type":"private"}}}'
    monkeypatch.setattr(owner_report.http.client, "HTTPSConnection", lambda *_args, **_kw: conn)
    owner_report.send_document(cfg, "public-schedule.json", {"lessons": []})
    args = conn.request.call_args.args
    assert args[1].endswith("/sendDocument")
    assert b'name="chat_id"\r\n\r\n456' in args[2]
    assert b'name="protect_content"\r\n\r\ntrue' in args[2]
    conn.getresponse.return_value.read.return_value = b'{"ok":true,"result":{"chat":{"id":999,"type":"group"}}}'
    with pytest.raises(RuntimeError):
        owner_report.send_document(cfg, "public-schedule.json", {"lessons": []})
