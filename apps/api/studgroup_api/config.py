from typing import Literal, Self

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SG_",
        hide_input_in_errors=True,
        validate_default=True,
        extra="forbid",
    )

    environment: Literal["local", "test", "staging", "production"] = "local"
    database_url: SecretStr = SecretStr("")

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
        return self
