"""Synthetic-only registration identity, progress and revocable sessions."""

import sqlalchemy as sa
from alembic import op

revision = "0002_registration_identity"
down_revision = "0001_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("display_name", sa.String(80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "display_name IS NULL OR char_length(display_name) BETWEEN 1 AND 80",
            name="ck_users_display_name",
        ),
    )
    op.create_table(
        "telegram_accounts",
        sa.Column("telegram_user_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "telegram_user_id BETWEEN 1 AND 4503599627370495",
            name="ck_telegram_accounts_id",
        ),
        sa.UniqueConstraint("user_id", name="uq_telegram_accounts_user"),
    )
    op.create_table(
        "registration_sessions",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("next_step", sa.String(32), nullable=False),
        sa.Column("test_consent_version", sa.String(64), nullable=False),
        sa.Column("test_consent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "next_step IN ('display_name', 'academic_group')",
            name="ck_registration_sessions_step",
        ),
    )
    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("token_digest", sa.LargeBinary(), nullable=False),
        sa.Column("proof_digest", sa.LargeBinary(), nullable=False),
        sa.Column("proof_valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("scope", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("token_digest", name="uq_auth_sessions_token"),
        sa.UniqueConstraint("proof_digest", name="uq_auth_sessions_proof"),
        sa.CheckConstraint("octet_length(token_digest) = 32", name="ck_auth_sessions_token"),
        sa.CheckConstraint("octet_length(proof_digest) = 32", name="ck_auth_sessions_proof"),
        sa.CheckConstraint("scope = 'registration'", name="ck_auth_sessions_scope"),
        sa.CheckConstraint("expires_at > created_at", name="ck_auth_sessions_expiry"),
    )
    op.create_index("ix_auth_sessions_user_id", "auth_sessions", ["user_id"])


def downgrade() -> None:
    # Destructive to synthetic data; only run against a disposable test DB.
    op.drop_index("ix_auth_sessions_user_id", table_name="auth_sessions")
    op.drop_table("auth_sessions")
    op.drop_table("registration_sessions")
    op.drop_table("telegram_accounts")
    op.drop_table("users")
