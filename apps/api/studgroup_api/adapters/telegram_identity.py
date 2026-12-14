"""Telegram WebApp HMAC verification; no network calls or persisted raw payloads."""

import hashlib
import hmac
import json
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl

from studgroup_api.domain.registration import (
    MAX_TELEGRAM_ID,
    PROOF_FUTURE_TOLERANCE_SECONDS,
    PROOF_MAX_AGE_SECONDS,
    RegistrationCode,
    RegistrationError,
    VerifiedProof,
)


def invalid() -> RegistrationError:
    return RegistrationError(RegistrationCode.INVALID_PROOF)


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise invalid()
        result[key] = value
    return result


def reject_constant(_: str) -> object:
    raise invalid()


def ensure_fresh(proof: VerifiedProof, now: datetime) -> None:
    if now > proof.valid_until or proof.auth_date > now + timedelta(
        seconds=PROOF_FUTURE_TOLERANCE_SECONDS
    ):
        raise RegistrationError(RegistrationCode.EXPIRED_PROOF)


def verify_init_data(raw: str, signing_key: str, now: datetime) -> VerifiedProof:
    if not 1 <= len(raw) <= 16384 or re.search(r"%(?![0-9A-Fa-f]{2})", raw):
        raise invalid()
    try:
        pairs = parse_qsl(
            raw, keep_blank_values=True, strict_parsing=True,
            encoding="utf-8", errors="strict", max_num_fields=64,
        )
        fields: dict[str, str] = {}
        for key, value in pairs:
            if (
                not re.fullmatch(r"[A-Za-z0-9_]+", key)
                or key in fields
                or "\n" in value or "\r" in value or "\x00" in value
            ):
                raise invalid()
            # Verify Unicode can be encoded without lone surrogates.
            value.encode("utf-8")
            fields[key] = value
        hash_text = fields.pop("hash")
        if not re.fullmatch(r"[0-9A-Fa-f]{64}", hash_text):
            raise invalid()
        received = bytes.fromhex(hash_text)
        check = "\n".join(f"{key}={fields[key]}" for key in sorted(fields))
        derived = hmac.digest(b"WebAppData", signing_key.encode("utf-8"), "sha256")
        expected = hmac.digest(derived, check.encode("utf-8"), "sha256")
        if not hmac.compare_digest(received, expected):
            raise invalid()
        # Only trust/parse identity after verifying the exact signed fields.
        date_text = fields["auth_date"]
        if not re.fullmatch(r"[0-9]{1,12}", date_text):
            raise invalid()
        auth_date = datetime.fromtimestamp(int(date_text), UTC)
        valid_until = auth_date + timedelta(seconds=PROOF_MAX_AGE_SECONDS)
        user = json.loads(
            fields["user"], object_pairs_hook=unique_object, parse_constant=reject_constant,
        )
        if not isinstance(user, dict):
            raise invalid()
        telegram_id = user.get("id")
        if type(telegram_id) is not int or not 1 <= telegram_id <= MAX_TELEGRAM_ID:
            raise invalid()
        proof = VerifiedProof(
            telegram_id, hashlib.sha256(received).digest(), auth_date, valid_until
        )
    except (ValueError, KeyError, OverflowError, OSError, UnicodeError, RecursionError):
        raise invalid() from None
    ensure_fresh(proof, now)
    return proof
