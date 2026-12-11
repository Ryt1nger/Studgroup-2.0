from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from studgroup_api.storage.database import Base


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "display_name IS NULL OR char_length(display_name) BETWEEN 1 AND 80",
            name="ck_users_display_name",
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    display_name: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TelegramAccount(Base):
    __tablename__ = "telegram_accounts"
    __table_args__ = (
        CheckConstraint(
            "telegram_user_id BETWEEN 1 AND 4503599627370495",
            name="ck_telegram_accounts_id",
        ),
        UniqueConstraint("user_id", name="uq_telegram_accounts_user"),
    )
    telegram_user_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RegistrationProgress(Base):
    __tablename__ = "registration_sessions"
    __table_args__ = (
        CheckConstraint(
            "next_step IN ('display_name', 'academic_group')",
            name="ck_registration_sessions_step",
        ),
    )
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    next_step: Mapped[str] = mapped_column(String(32))
    test_consent_version: Mapped[str] = mapped_column(String(64))
    test_consent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    __table_args__ = (
        UniqueConstraint("token_digest", name="uq_auth_sessions_token"),
        UniqueConstraint("proof_digest", name="uq_auth_sessions_proof"),
        CheckConstraint("octet_length(token_digest) = 32", name="ck_auth_sessions_token"),
        CheckConstraint("octet_length(proof_digest) = 32", name="ck_auth_sessions_proof"),
        CheckConstraint("scope = 'registration'", name="ck_auth_sessions_scope"),
        CheckConstraint("expires_at > created_at", name="ck_auth_sessions_expiry"),
        Index("ix_auth_sessions_user_id", "user_id"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    token_digest: Mapped[bytes] = mapped_column(LargeBinary)
    proof_digest: Mapped[bytes] = mapped_column(LargeBinary)
    proof_valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    scope: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
