"""Separate opt-in server configuration for a dedicated real test bot."""
import re
from typing import Self

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class TelegramLiveSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SG_TELEGRAM_", hide_input_in_errors=True, extra="forbid", frozen=True,
    )

    test_bot_enabled: bool = False
    client_bot_enabled: bool = False

    @property
    def enabled(self) -> bool:
        return self.test_bot_enabled != self.client_bot_enabled

    bot_token: SecretStr | None = None
    bot_username: str | None = None
    webhook_secret: SecretStr | None = None

    @model_validator(mode="after")
    def validate_live(self) -> Self:
        if self.test_bot_enabled and self.client_bot_enabled:
            raise ValueError("Conflicting Telegram environments")
        if not self.enabled:
            if any(value is not None for value in (
                self.bot_token, self.bot_username, self.webhook_secret,
            )):
                raise ValueError("Telegram live configuration is disabled")
            return self
        token = self.bot_token.get_secret_value() if self.bot_token else ""
        secret = self.webhook_secret.get_secret_value() if self.webhook_secret else ""
        if (
            not re.fullmatch(r"[1-9][0-9]{0,15}:[A-Za-z0-9_-]{20,128}", token)
            or not 0 < int(token.split(":", 1)[0]) < (1 << 52)
            or not self.bot_username
            or not re.fullmatch(r"[a-z][a-z0-9_]{1,28}bot", self.bot_username, re.IGNORECASE | re.ASCII)
            or not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", secret)
            or secret == token.split(":", 1)[-1]
        ):
            raise ValueError("Invalid dedicated Telegram test-bot configuration")
        return self

    def bot_id(self) -> int:
        return int(self.token().split(":", 1)[0])

    def token(self) -> str:
        if not self.enabled or self.bot_token is None:
            raise RuntimeError("Telegram test bot disabled")
        return self.bot_token.get_secret_value()

    def username(self) -> str:
        if not self.enabled or self.bot_username is None:
            raise RuntimeError("Telegram test bot disabled")
        return self.bot_username

    def secret(self) -> str:
        if not self.enabled or self.webhook_secret is None:
            raise RuntimeError("Telegram test bot disabled")
        return self.webhook_secret.get_secret_value()

    @property
    def namespace(self) -> str:
        return f"telegram:{self.bot_id()}"
