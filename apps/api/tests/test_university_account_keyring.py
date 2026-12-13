"""Stable synthetic keyring tests. Never use live credentials or a cloud provider."""

import base64
import json
import os
import subprocess
import sys
from dataclasses import replace
from uuid import UUID

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr, ValidationError
from test_registration_api import TEST_LK_KEYRING, settings

from studgroup_api.adapters.university_account_crypto import (
    TEST_KEY_ID,
    EnvelopeCipher,
    SyntheticKeyProvider,
)
from studgroup_api.config import Settings
from studgroup_api.domain.university_account import AccountError, AuthorizedContext, Credentials

CONTEXT = AuthorizedContext(UUID(int=1), "ranepa", UUID(int=2), UUID(int=3), 1)
CREDS = Credentials("synthetic-keyring-login", "  synthetic-keyring-password Ж  ")


def new_key():
    return base64.urlsafe_b64encode(AESGCM.generate_key(bit_length=256)).decode("ascii")


def keyring(active, keys):
    return json.dumps({"active_version": active, "keys": keys})


def cipher(raw):
    return EnvelopeCipher(SyntheticKeyProvider(raw, environment="test"))


def test_recreate_provider_and_session():
    raw = TEST_LK_KEYRING.get_secret_value()
    first = cipher(raw).seal(CREDS, CONTEXT, 1)
    second = cipher(raw)
    assert second.open(first, replace(CONTEXT, session_id=UUID(int=99)), 1) == CREDS
    assert first.wrapped_key.key_id == TEST_KEY_ID
    assert first.wrapped_key.key_version == "test-v1"
    assert raw not in repr(second)
    assert raw not in repr(settings())
    assert CREDS.password not in repr(first)


def test_separate_process_can_open_same_envelope():
    raw = TEST_LK_KEYRING.get_secret_value()
    first = cipher(raw).seal(CREDS, CONTEXT, 1)
    # Pass only ciphertext metadata through stdin; the key travels in the
    # child environment, never command-line arguments, logs or a file.
    payload = {
        "nonce": first.nonce.hex(), "ciphertext": first.ciphertext.hex(),
        "key_id": first.wrapped_key.key_id, "version": first.wrapped_key.key_version,
        "wrap_nonce": first.wrapped_key.nonce.hex(), "wrapped": first.wrapped_key.ciphertext.hex(),
    }
    script = """
import json, os, sys
from uuid import UUID
from studgroup_api.adapters.university_account_crypto import Envelope, EnvelopeCipher, SyntheticKeyProvider, WrappedKey
from studgroup_api.domain.university_account import AuthorizedContext, Credentials
p = json.load(sys.stdin)
cipher = EnvelopeCipher(SyntheticKeyProvider(os.environ["SG_REGISTRATION_TEST_LK_KEYRING"], environment="test"))
envelope = Envelope(bytes.fromhex(p["nonce"]), bytes.fromhex(p["ciphertext"]), WrappedKey(p["key_id"], p["version"], bytes.fromhex(p["wrap_nonce"]), bytes.fromhex(p["wrapped"])))
context = AuthorizedContext(UUID(int=1), "ranepa", UUID(int=99), UUID(int=3), 1)
if cipher.open(envelope, context, 1) != Credentials("synthetic-keyring-login", "  synthetic-keyring-password Ж  "):
    sys.exit(1)
"""
    child = subprocess.run(
        [sys.executable, "-c", script],
        input=json.dumps(payload), text=True, capture_output=True, timeout=20,
        env={**os.environ, "SG_REGISTRATION_TEST_LK_KEYRING": raw},
        check=False,
    )
    assert child.returncode == 0
    assert child.stdout == "" and child.stderr == ""


def test_rotation_keeps_old_reads_and_uses_new_version():
    keys = {"v1": new_key(), "v2": new_key()}
    first = cipher(keyring("v1", {"v1": keys["v1"]})).seal(CREDS, CONTEXT, 1)
    rotated_provider = cipher(keyring("v2", keys))
    assert rotated_provider.open(first, CONTEXT, 1) == CREDS
    newer = rotated_provider.seal(CREDS, CONTEXT, 2)
    assert newer.wrapped_key.key_version == "v2"
    assert newer.nonce != first.nonce
    rewrapped = rotated_provider.rewrap(first, CONTEXT, 1)
    assert rewrapped.wrapped_key.key_version == "v2"
    assert rewrapped.ciphertext == first.ciphertext
    assert rewrapped.nonce == first.nonce
    only_new = cipher(keyring("v2", {"v2": keys["v2"]}))
    assert only_new.open(rewrapped, CONTEXT, 1) == CREDS
    with pytest.raises(AccountError, match="credential_integrity_error"):
        only_new.open(first, CONTEXT, 1)


@pytest.mark.parametrize("kind", ["wrong_key", "unknown_version", "legacy", "changed_version", "missing"])
def test_fail_closed_without_original_key(kind):
    raw = TEST_LK_KEYRING.get_secret_value()
    original = cipher(raw).seal(CREDS, CONTEXT, 1)
    candidate = cipher(raw)
    if kind == "wrong_key":
        candidate = cipher(keyring("test-v1", {"test-v1": new_key()}))
    elif kind == "unknown_version":
        candidate = cipher(keyring("v2", {"v2": new_key()}))
    elif kind == "legacy":
        original = replace(original, wrapped_key=replace(original.wrapped_key, key_id="synthetic-local"))
    elif kind == "changed_version":
        original = replace(original, wrapped_key=replace(original.wrapped_key, key_version="other"))
    else:
        candidate = cipher(None)
    with pytest.raises(AccountError, match="credential_integrity_error"):
        candidate.open(original, CONTEXT, 1)


def test_missing_configuration_never_generates_a_key():
    with pytest.raises(AccountError, match="credential_encryption_unavailable"):
        cipher(None).seal(CREDS, CONTEXT, 1)


@pytest.mark.parametrize("kind", [
    "empty", "wrong_type", "unknown_field", "bad_active", "duplicate_field",
    "duplicate_version", "invalid_version", "short_key", "invalid_encoding",
    "same_material", "too_many", "oversize",
])
def test_bad_configuration_rejected_without_secret_echo(kind):
    k = new_key()
    valid = keyring("v1", {"v1": k})
    bad = {
        "empty": "",
        "wrong_type": "[]",
        "unknown_field": json.dumps({"active_version": "v1", "keys": {"v1": k}, "secret": k}),
        "bad_active": keyring("v2", {"v1": k}),
        "duplicate_field": '{"active_version":"v1",' + valid[1:],
        "duplicate_version": '{"active_version":"v1","keys":{"v1":"' + k + '","v1":"' + k + '"}}',
        "invalid_version": keyring("v 1", {"v 1": k}),
        "short_key": keyring("v1", {"v1": "YQ=="}),
        "invalid_encoding": keyring("v1", {"v1": "!" * 44}),
        "same_material": keyring("v1", {"v1": k, "v2": k}),
        "too_many": keyring("0", {str(i): new_key() for i in range(9)}),
        "oversize": "x" * 4097,
    }[kind]
    with pytest.raises(ValueError, match="Invalid synthetic LK keyring configuration") as exc:
        cipher(bad)
    assert k not in str(exc.value)
    with pytest.raises(ValidationError) as settings_error:
        Settings(**{
            **settings().model_dump(), "registration_test_lk_keyring": SecretStr(bad),
        })
    assert k not in str(settings_error.value)


@pytest.mark.parametrize("environment", ["local", "staging", "production"])
def test_keyring_not_usable_outside_test(environment):
    raw = TEST_LK_KEYRING.get_secret_value()
    with pytest.raises(ValueError, match="requires test environment"):
        SyntheticKeyProvider(raw, environment=environment)
    dsn = (
        "postgresql+psycopg://studgroup@localhost/studgroup_test"
        if environment == "local" else
        "postgresql+psycopg://studgroup@remote.invalid/studgroup?sslmode=verify-full"
    )
    with pytest.raises(ValidationError, match="requires enabled test registration"):
        Settings(
            environment=environment, database_url=SecretStr(dsn),
            ydb_endpoint=None, ydb_database=None,
            registration_test_enabled=False, registration_test_lk_keyring=SecretStr(raw),
        )


def test_keyring_rejected_when_test_registration_disabled():
    with pytest.raises(ValidationError, match="requires enabled test registration"):
        Settings(**{
            **settings(enabled=False, live=False).model_dump(),
            "registration_test_lk_keyring": TEST_LK_KEYRING,
        })
