"""Shared chat binding and observation fencing (Agent 06; follows Agent 04)."""
from alembic import op
from sqlalchemy import text

revision = "0003_telegram_connection"
down_revision = "0002_academic_groups"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE studgroup_product.telegram_chat_observations (
            chat_id BIGINT PRIMARY KEY CHECK (chat_id < 0),
            epoch BIGINT NOT NULL DEFAULT 0 CHECK (epoch >= 0)
        )
    """)
    op.execute("""
        CREATE TABLE studgroup_product.telegram_group_connections (
            group_id UUID PRIMARY KEY REFERENCES studgroup_product.academic_groups(id)
                ON DELETE RESTRICT,
            chat_id BIGINT NOT NULL UNIQUE
                REFERENCES studgroup_product.telegram_chat_observations(chat_id)
                ON DELETE RESTRICT,
            operation_id UUID NOT NULL UNIQUE,
            binding_revision BIGINT NOT NULL CHECK (binding_revision > 0),
            installation VARCHAR(32) NOT NULL CHECK (
                installation IN ('active', 'removed', 'insufficient_permissions', 'connection_lost')
            ),
            verified_at TIMESTAMPTZ NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE studgroup_product.telegram_applied_events (
            operation_id UUID PRIMARY KEY,
            chat_id BIGINT NOT NULL
                REFERENCES studgroup_product.telegram_chat_observations(chat_id)
                ON DELETE RESTRICT,
            installation VARCHAR(32) CHECK (
                installation IN ('active', 'removed', 'insufficient_permissions', 'connection_lost')
            )
        )
    """)
    for table in (
        "telegram_chat_observations", "telegram_group_connections", "telegram_applied_events",
    ):
        op.execute(f"REVOKE ALL ON studgroup_product.{table} FROM PUBLIC")


def downgrade() -> None:
    connection = op.get_bind()
    for table in (
        "telegram_group_connections", "telegram_applied_events", "telegram_chat_observations",
    ):
        if connection.execute(text(
            f"SELECT EXISTS (SELECT 1 FROM studgroup_product.{table})"
        )).scalar_one():
            raise RuntimeError("Nonempty Telegram connection schema requires approved disposition")
    op.execute("DROP TABLE studgroup_product.telegram_applied_events")
    op.execute("DROP TABLE studgroup_product.telegram_group_connections")
    op.execute("DROP TABLE studgroup_product.telegram_chat_observations")
