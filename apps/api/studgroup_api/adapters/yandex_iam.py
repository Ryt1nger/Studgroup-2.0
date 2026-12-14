"""Renewable staging IAM credentials, using the documented PS256 JWT exchange.

Only the dedicated service account key file is read. No env fallback, network
redirects, token-bearing logs or dependency on an unpinned additional SDK.
"""
import base64
import http.client
import json
import re
import ssl
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from time import time
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

HOST = "iam.api.cloud.yandex.net"
PATH = "/iam/v1/tokens"
AUDIENCE = "https://" + HOST + PATH
HEADER = "x-ydb-auth-ticket"
MAX_BYTES = 32768


def encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def json_segment(data: dict[str, object]) -> str:
    return encode(json.dumps(data, separators=(",", ":")).encode("utf-8"))


def exchange(jwt: str) -> tuple[str, float]:
    conn = http.client.HTTPSConnection(HOST, timeout=8, context=ssl.create_default_context())
    try:
        conn.request("POST", PATH, json.dumps({"jwt": jwt}).encode(), {
            "Content-Type": "application/json", "Accept": "application/json",
        })
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError("IAM exchange rejected")
        body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise RuntimeError("IAM response too large")
        data = json.loads(body)
        token = data["iamToken"]
        expiry = datetime.fromisoformat(data["expiresAt"].replace("Z", "+00:00"))
        if (
            not isinstance(token, str) or not re.fullmatch(r"[!-~]{20,8192}", token)
            or expiry.tzinfo is None or expiry.timestamp() <= time() + 120
        ):
            raise RuntimeError("IAM response invalid")
        return token, expiry.timestamp()
    except Exception:
        raise RuntimeError("IAM exchange unavailable") from None
    finally:
        conn.close()


class ServiceAccountCredentials:
    """YDB credential protocol: cached token and renewal before expiration."""

    def __init__(self, account_id: str, key_id: str, key: rsa.RSAPrivateKey) -> None:
        self._account_id = account_id
        self._key_id = key_id
        self._key = key
        self._lock = Lock()
        self._token: str | None = None
        self._expires = 0.0

    @classmethod
    def from_file(cls, filename: str) -> "ServiceAccountCredentials":
        try:
            with Path(filename).open("rb") as stream:
                raw = stream.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError("key too large")
            data = json.loads(raw)
            account_id, key_id = data["service_account_id"], data["id"]
            pem = data["private_key"]
            if not all(
                isinstance(value, str) and re.fullmatch(r"[a-z0-9]{10,64}", value)
                for value in (account_id, key_id)
            ):
                raise ValueError("invalid identifiers")
            if not isinstance(pem, str):
                raise ValueError("invalid key")
            # Yandex authorized-key files can contain a descriptive line before PEM.
            offset = pem.index("-----BEGIN PRIVATE KEY-----")
            key = serialization.load_pem_private_key(pem[offset:].encode(), password=None)
            if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
                raise ValueError("invalid signing key")
            return cls(account_id, key_id, key)
        except Exception:
            raise RuntimeError("Service account key unavailable or invalid") from None

    def _jwt(self) -> str:
        now = int(datetime.now(UTC).timestamp())
        payload = ".".join((
            json_segment({"alg": "PS256", "typ": "JWT", "kid": self._key_id}),
            json_segment({"iss": self._account_id, "aud": AUDIENCE, "iat": now, "exp": now + 300}),
        ))
        signature = self._key.sign(
            payload.encode("ascii"),
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32),
            hashes.SHA256(),
        )
        return payload + "." + encode(signature)

    def get_auth_token(self) -> str:
        with self._lock:
            if self._token is not None and time() < self._expires - 120:
                return self._token
            try:
                self._token, self._expires = exchange(self._jwt())
            except Exception:
                # A temporary exchange outage must not disclose secrets or use an expired token.
                if self._token is None or time() >= self._expires - 30:
                    raise RuntimeError("IAM credentials unavailable") from None
                return self._token
            return self._token

    def auth_metadata(self) -> list[tuple[str, str]]:
        return [(HEADER, self.get_auth_token())]

    def _update_driver_config(self, driver_config: Any) -> None:
        # Protocol hook; IAM destination is intentionally not configurable.
        return None
