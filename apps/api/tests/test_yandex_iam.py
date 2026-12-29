import base64
import json
from time import time

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from pydantic import SecretStr, ValidationError

from studgroup_api.adapters import yandex_iam
from studgroup_api.config import Settings


def test_exchange_signature_cache_and_expiry(monkeypatch, tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    path = tmp_path / "test.json"
    path.write_text(json.dumps({"id": "testkey123456", "service_account_id": "testaccount123456",
                                "private_key": pem}))
    credentials = yandex_iam.ServiceAccountCredentials.from_file(str(path))
    calls = []

    def fake_exchange(jwt):
        head, body, signature = jwt.split(".")
        def decode(value):
            return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        assert json.loads(decode(head))["alg"] == "PS256"
        assert json.loads(decode(body))["aud"] == yandex_iam.AUDIENCE
        key.public_key().verify(decode(signature), (head + "." + body).encode(),
                                padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32),
                                hashes.SHA256())
        calls.append(jwt)
        return "synthetic-token", time() + 3600

    monkeypatch.setattr(yandex_iam, "exchange", fake_exchange)
    assert credentials.get_auth_token() == "synthetic-token"
    assert credentials.auth_metadata() == [(yandex_iam.HEADER, "synthetic-token")]
    assert len(calls) == 1
    credentials._expires = time() - 1
    assert credentials.get_auth_token() == "synthetic-token"
    assert len(calls) == 2


def test_invalid_key_has_sanitized_error(tmp_path):
    path = tmp_path / "test.json"
    path.write_text('{"private_key":"synthetic-private-sentinel"}')
    with pytest.raises(RuntimeError, match="Service account key unavailable or invalid") as error:
        yandex_iam.ServiceAccountCredentials.from_file(str(path))
    assert "synthetic-private-sentinel" not in str(error.value)
    assert error.value.__suppress_context__


def test_cloud_credentials_fail_closed(monkeypatch):
    for name in ("SG_YDB_ENDPOINT", "SG_YDB_DATABASE", "SG_YDB_ACCESS_TOKEN", "SG_YDB_CA_FILE"):
        monkeypatch.delenv(name, raising=False)
    args = dict(environment="staging",
                database_url=SecretStr("postgresql+psycopg://user@db.example/postgres?sslmode=verify-full"),
                ydb_endpoint="grpcs://ydb.serverless.yandexcloud.net:2135",
                ydb_database="/ru-central1/testfolder/testdatabase",
                ydb_service_account_key_file="/etc/secrets/ydb-key.json")
    assert Settings(**args).ydb_service_account_key_file == "/etc/secrets/ydb-key.json"
    with pytest.raises(ValidationError):
        Settings(**{**args, "ydb_endpoint": "grpcs://remote.invalid:2135"})
    with pytest.raises(ValidationError):
        Settings(**{**args, "environment": "production"})
    with pytest.raises(ValidationError):
        Settings(**{**args, "ydb_access_token": SecretStr("synthetic-token")})
    with pytest.raises(ValidationError):
        Settings(**{**args, "ydb_service_account_key_file": "/etc/secrets/../key.json"})
