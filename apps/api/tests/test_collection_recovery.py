"""Regression coverage for collection recovery without replay of writes."""

from contextlib import nullcontext
from time import monotonic
from unittest.mock import MagicMock, Mock

import pytest
import ydb

from studgroup_api.domain.bootstrap import personal_retry
from studgroup_api.storage.ydb import YdbDependencyUnavailable, YdbStore


@pytest.mark.parametrize("reason", ["lk_session_missing", "lk_session_expired"])
def test_one_session_refresh(reason):
    assert personal_retry(reason, True, 1)
    assert not personal_retry(reason, True, 2)
    assert not personal_retry(reason, False, 1)
    assert personal_retry("source_unavailable", True, 2)


def store_stub():
    store = object.__new__(YdbStore)
    store.driver = Mock()
    store.pool = Mock()
    store.consent_version = None
    store.lk_worker = True
    store.allow_prior_pilot = False
    return store


def test_bad_checkout_before_callback_is_recoverable():
    store = store_stub()
    session = MagicMock()
    store.pool.checkout.side_effect = [ydb.BadSession("synthetic"), nullcontext(session)]
    callback = Mock(return_value=42)
    assert store.transaction_once(callback, monotonic() + 3) == 42
    assert store.pool.checkout.call_count == 2
    callback.assert_called_once()
    session.transaction.return_value.commit.assert_called_once()


def test_no_replay_after_commit_failure():
    store = store_stub()
    session = MagicMock()
    store.pool.checkout.return_value = nullcontext(session)
    session.transaction.return_value.commit.side_effect = ydb.Unavailable("synthetic")
    callback = Mock()
    with pytest.raises(YdbDependencyUnavailable, match="ydb_connection"):
        store.run_native(callback, deadline=monotonic() + 3)
    callback.assert_called_once()
    store.pool.checkout.assert_called_once()


def test_no_retry_on_denied_connection():
    store = store_stub()
    store.driver.wait.side_effect = ydb.Unauthorized("synthetic")
    callback = Mock()
    with pytest.raises(YdbDependencyUnavailable, match="ydb_unauthorized"):
        store.transaction_once(callback, monotonic() + 3)
    callback.assert_not_called()
    store.driver.wait.assert_called_once()
