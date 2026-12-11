import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl, urlencode

import pytest

from studgroup_api.adapters.telegram_identity import verify_init_data
from studgroup_api.domain.registration import (
    MAX_TELEGRAM_ID,
    RegistrationCode,
    RegistrationError,
    normalize_display_name,
)

# Fixture-only key, never a Telegram bot token.
TEST_KEY = "synthetic-" + "x" * 40
NOW = datetime(2026, 1, 1, tzinfo=UTC)


def signed(fields: dict[str, str], key: str = TEST_KEY) -> str:
    # Independent reference signing construction (not the verification function).
    secret = hmac.new(b"WebAppData", key.encode(), hashlib.sha256).digest()
    data = "\n".join(sorted(f"{k}={v}" for k, v in fields.items()))
    return urlencode({
        **fields,
        "hash": hmac.new(secret, data.encode(), hashlib.sha256).hexdigest(),
    })


def proof_fields(user_id: int = 123456, now: datetime = NOW, nonce: str = "fixture"):
    return {
        "auth_date": str(int(now.timestamp())),
        "user": json.dumps({"id": user_id, "first_name": "synthetic-private-name"}),
        "query_id": nonce,
        "signature": "synthetic-signature-field",
    }


def test_signature_and_equivalent_encodings() -> None:
    raw = signed(proof_fields(MAX_TELEGRAM_ID))
    result = verify_init_data(raw, TEST_KEY, NOW)
    assert result.telegram_user_id == MAX_TELEGRAM_ID
    reordered = urlencode(list(reversed(parse_qsl(raw)))).replace("+", "%20")
    assert verify_init_data(reordered, TEST_KEY, NOW).digest == result.digest
    upper_hash = dict(parse_qsl(raw))
    upper_hash["hash"] = upper_hash["hash"].upper()
    assert verify_init_data(urlencode(upper_hash), TEST_KEY, NOW).digest == result.digest
    assert result.valid_until == NOW + timedelta(seconds=300)


@pytest.mark.parametrize("offset, accepted", [
    (-301, False), (-300, True), (30, True), (31, False),
])
def test_time_window(offset, accepted) -> None:
    raw = signed(proof_fields(now=NOW + timedelta(seconds=offset)))
    if accepted:
        verify_init_data(raw, TEST_KEY, NOW)
    else:
        with pytest.raises(RegistrationError) as exc:
            verify_init_data(raw, TEST_KEY, NOW)
        assert exc.value.code == RegistrationCode.EXPIRED_PROOF


@pytest.mark.parametrize("user", [
    '{"id":0}', '{"id":-1}', '{"id":4503599627370496}',
    '{"id":true}', '{"id":"123"}', '{"id":1.0}', '{"id":1,"id":2}',
    '{"username":"synthetic"}', '[]', '{bad', '{"id":1,"name":NaN}',
])
def test_invalid_signed_identity(user) -> None:
    with pytest.raises(RegistrationError) as exc:
        verify_init_data(signed({**proof_fields(), "user": user}), TEST_KEY, NOW)
    assert exc.value.code == RegistrationCode.INVALID_PROOF


@pytest.mark.parametrize("variant", [
    "tamper", "duplicate", "bad_percent", "invalid_utf8", "missing_hash", "wrong_key",
    "missing_user", "newline", "bad_hash", "missing_date", "bad_date",
])
def test_invalid_proofs(variant) -> None:
    fields = proof_fields()
    raw = signed(fields)
    if variant == "tamper":
        raw = raw.replace("fixture", "changed")
    elif variant == "duplicate":
        raw += "&auth_date=1"
    elif variant == "bad_percent":
        raw += "&x=%GG"
    elif variant == "invalid_utf8":
        raw += "&x=%FF"
    elif variant == "missing_hash":
        raw = urlencode(fields)
    elif variant == "wrong_key":
        raw = signed(fields, "different-synthetic-key")
    elif variant == "missing_user":
        del fields["user"]
        raw = signed(fields)
    elif variant == "newline":
        raw = signed({**fields, "query_id": "first\nsecond"})
    elif variant == "bad_hash":
        raw = urlencode({**fields, "hash": "bad"})
    elif variant == "missing_date":
        del fields["auth_date"]
        raw = signed(fields)
    elif variant == "bad_date":
        raw = signed({**fields, "auth_date": "1.5"})
    with pytest.raises(RegistrationError) as exc:
        verify_init_data(raw, TEST_KEY, NOW)
    assert exc.value.code == RegistrationCode.INVALID_PROOF


@pytest.mark.parametrize("raw, expected", [
    ("  Саша\u00a0  Иванов  ", "Саша Иванов"),
    ("Jose\u0301", "José"),
    ("李 小龍", "李 小龍"),
    ("مریم\u200cعلی", "مریم\u200cعلی"),
    ("Alex 👩\u200d💻", "Alex 👩\u200d💻"),
    ("O’Connor", "O’Connor"),
    ("A" * 80, "A" * 80),
])
def test_valid_names(raw, expected) -> None:
    assert normalize_display_name(raw) == expected


@pytest.mark.parametrize("raw", [
    "", "  ", "A" * 81, " " * 257, "x\nY", "x\tY", "x\u202eY",
    "x\u2028Y", "\u200d", "x \u200dY", "\ud800", "\ue000", "---",
])
def test_invalid_names(raw) -> None:
    with pytest.raises(RegistrationError) as exc:
        normalize_display_name(raw)
    assert exc.value.code == RegistrationCode.VALIDATION
