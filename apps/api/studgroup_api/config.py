import os
import re
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from studgroup_api.adapters.university_account_crypto import validate_test_keyring
from studgroup_api.staging_targets import (
    PG_CA,
    YDB_DATABASE,
    YDB_ENDPOINT,
    YDB_KEY,
    approved_postgres,
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SG_",
        hide_input_in_errors=True,
        validate_default=True,
        extra="forbid",
    )

    environment: Literal["local", "test", "staging", "production"] = "local"
    database_url: SecretStr = SecretStr("")
    ydb_endpoint: str | None = None
    ydb_database: str | None = None
    ydb_access_token: SecretStr | None = None
    ydb_ca_file: str | None = None
    ydb_service_account_key_file: str | None = None
    database_ca_file: str | None = None
    staging_initialize_schema: bool = False
    staging_identity_enabled: bool = False
    staging_collection_enabled: bool = False
    staging_owner_only: bool = False
    staging_vps_enabled: bool = False
    staging_owner_data_reports: bool = False
    staging_lk_worker_enabled: bool = False
    staging_client_keyring: SecretStr | None = None

    @property
    def staging_client(self) -> bool:
        return self.staging_client_keyring is not None
    staging_allowed_telegram_ids: str = ""
    registration_client_bot_username: str | None = None
    registration_client_webhook_secret: SecretStr | None = None
    registration_client_origin: str | None = None
    registration_client_bot_token: SecretStr | None = None
    registration_client_lk_keyring: SecretStr | None = None
    registration_test_enabled: bool = False
    registration_test_signing_key: SecretStr | None = None
    registration_test_origin: str = "https://testserver"
    registration_test_lk_keyring: SecretStr | None = None

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr) -> SecretStr:
        try:
            url = make_url(value.get_secret_value())
        except ArgumentError:
            raise ValueError("SG_DATABASE_URL must be a PostgreSQL DSN") from None
        if url.drivername != "postgresql+psycopg" or not url.host or not url.database:
            raise ValueError("SG_DATABASE_URL must use postgresql+psycopg with host and database")
        # Do not let DSN query parameters override bounded driver settings or add hosts.
        if set(url.query) - {"sslmode", "sslrootcert"}:
            raise ValueError("Unsupported database connection options")
        return value

    @model_validator(mode="after")
    def validate_environment(self) -> Self:
        url = make_url(self.database_url.get_secret_value())
        if self.environment in {"local", "test"}:
            if url.host not in {"localhost", "127.0.0.1", "::1", "db"}:
                raise ValueError("Local/test database must be on the isolated local network")
            if url.database != "studgroup_test":
                raise ValueError("Local/test database must be named studgroup_test")
        elif url.query.get("sslmode") != "verify-full":
            raise ValueError("Staging/production PostgreSQL requires sslmode=verify-full")
        if self.database_ca_file is not None:
            if self.environment not in {"staging", "production"} or "sslrootcert" in url.query:
                raise ValueError("Database CA file requires nonlocal DSN without a duplicate CA option")
        if self.staging_initialize_schema and self.environment != "staging":
            raise ValueError("Schema initialization is staging-only")
        self.validate_ydb()
        if self.registration_client_origin is not None:
            token = self.registration_client_bot_token
            if (self.environment != "production" or not self.ydb_endpoint
                    or self.registration_test_enabled or self.registration_test_signing_key
                    or self.staging_identity_enabled or token is None
                    or not self.registration_client_bot_username or not self.registration_client_webhook_secret
                    or not re.fullmatch(r"[1-9][0-9]{0,15}:[A-Za-z0-9_-]{20,128}", token.get_secret_value())
                    or not re.fullmatch(r"https://[a-z0-9-]+(?:\.[a-z0-9-]+)+", self.registration_client_origin)
                    or self.registration_client_lk_keyring is None):
                raise ValueError("Client registration requires dedicated production settings")
            validate_test_keyring(self.registration_client_lk_keyring.get_secret_value())
        elif any(x is not None for x in (self.registration_client_bot_token, self.registration_client_lk_keyring,
                                         self.registration_client_bot_username, self.registration_client_webhook_secret)):
            raise ValueError("Client secrets require an explicit client origin")
        if self.staging_vps_enabled and not self.staging_owner_only:
            raise ValueError("VPS pilot requires owner-only staging")
        if self.staging_owner_data_reports and not (self.staging_owner_only and self.staging_collection_enabled):
            raise ValueError("Owner reports require a closed owner-only collection pilot")
        if self.staging_owner_only and not (self.environment == "staging" and self.staging_client and self.staging_identity_enabled):
            raise ValueError("Owner-only restriction requires the closed staging client")
        if self.staging_collection_enabled and not self.staging_lk_worker_enabled:
            raise ValueError("Collection requires the closed login runtime")
        if self.staging_lk_worker_enabled and not (self.environment == "staging" and self.staging_client
                                                and self.staging_identity_enabled):
            raise ValueError("Worker requires the closed staging client")
        if self.staging_client_keyring is not None:
            if not self.staging_identity_enabled or self.environment != "staging":
                raise ValueError("Client staging requires restricted identity settings")
            validate_test_keyring(self.staging_client_keyring.get_secret_value())
        if self.staging_identity_enabled:
            if (
                self.environment != "staging" or self.staging_initialize_schema
                or self.registration_test_enabled or not approved_postgres(url)
                or self.database_ca_file != PG_CA or self.ydb_endpoint != YDB_ENDPOINT
                or self.ydb_database != YDB_DATABASE or self.ydb_service_account_key_file != YDB_KEY
                or self.ydb_access_token is not None
            ):
                raise ValueError("Closed pilot requires the approved staging databases")
            self.pilot_telegram_ids()
        elif self.staging_allowed_telegram_ids:
            raise ValueError("Pilot allowlist requires an explicitly enabled closed pilot")
        if self.registration_test_enabled:
            key = self.registration_test_signing_key
            if (
                self.environment != "test"
                or key is None
                or not re.fullmatch(r"synthetic-[A-Za-z0-9_-]{32,128}", key.get_secret_value())
                or not re.fullmatch(
                    r"https://(?:testserver|[a-z0-9-]+(?:\.[a-z0-9-]+)*\.test)(?::[0-9]{1,5})?",
                    self.registration_test_origin,
                )
            ):
                raise ValueError("Registration requires isolated synthetic test configuration")
        if self.registration_test_lk_keyring is not None:
            if self.environment != "test" or not self.registration_test_enabled:
                raise ValueError("Synthetic LK keyring requires enabled test registration")
            validate_test_keyring(self.registration_test_lk_keyring.get_secret_value())
        return self

    def pilot_telegram_ids(self) -> frozenset[int]:
        raw = self.staging_allowed_telegram_ids.split(",")
        if not 1 <= len(raw) <= 8 or any(
            not re.fullmatch(r"[1-9][0-9]{0,15}", value) for value in raw
        ):
            raise ValueError("Closed pilot needs explicit Telegram IDs")
        ids = frozenset(int(value) for value in raw)
        if len(ids) != len(raw) or any(value >= (1 << 52) for value in ids):
            raise ValueError("Invalid closed pilot allowlist")
        if self.staging_owner_only:
            admin = os.getenv("ADMIN_TELEGRAM_ID", "")
            if not re.fullmatch(r"[1-9][0-9]{0,15}", admin) or int(admin) not in ids:
                raise ValueError("Owner must belong to the approved closed pilot")
            return frozenset({int(admin)})
        return ids

    def validate_ydb(self) -> None:
        if self.ydb_endpoint is None and self.ydb_database is None:
            if (self.ydb_access_token is not None or self.ydb_ca_file is not None
                    or self.ydb_service_account_key_file is not None):
                raise ValueError("Incomplete YDB configuration")
            return
        if not self.ydb_endpoint or not self.ydb_database:
            raise ValueError("Incomplete YDB configuration")
        try:
            url = urlsplit(self.ydb_endpoint)
            port = url.port
        except ValueError:
            raise ValueError("Invalid YDB endpoint") from None
        if (
            not url.hostname or port is None or url.username or url.password
            or url.path or url.query or url.fragment
            or not re.fullmatch(r"/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", self.ydb_database)
        ):
            raise ValueError("Invalid YDB endpoint or database")
        if self.environment in {"local", "test"}:
            if (
                url.scheme != "grpc" or url.hostname not in {"localhost", "127.0.0.1", "::1", "ydb"}
                or self.ydb_database != "/local"
                or self.ydb_access_token is not None or self.ydb_ca_file is not None
                or self.ydb_service_account_key_file is not None
            ):
                raise ValueError("Local/test YDB must use an isolated anonymous local database")
        elif (
            url.scheme != "grpcs" or self.ydb_database == "/local"
            or (self.ydb_access_token is not None and not self.ydb_access_token.get_secret_value())
            or (self.ydb_service_account_key_file is not None and not self.ydb_service_account_key_file)
            or ((self.ydb_access_token is None) == (self.ydb_service_account_key_file is None))
            or url.hostname in {"localhost", "127.0.0.1", "::1", "ydb"}
        ):
            raise ValueError("Nonlocal YDB requires TLS and explicit credentials")

        if self.ydb_service_account_key_file is not None and (
            self.environment != "staging" or url.hostname != "ydb.serverless.yandexcloud.net"
            or port != 2135 or not self.ydb_service_account_key_file.startswith("/etc/secrets/")
            or self.ydb_service_account_key_file.count("/") != 3
            or not re.fullmatch(r"[A-Za-z0-9_-]+\.json", self.ydb_service_account_key_file.rsplit("/", 1)[-1])
            or not re.fullmatch(r"/ru-central1/[a-z0-9]+/[a-z0-9]+", self.ydb_database)
        ):
            raise ValueError("Service account credentials require the approved staging endpoint and secret file")
