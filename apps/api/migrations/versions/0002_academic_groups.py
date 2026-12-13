"""Private shared institution and academic group catalog."""

import sqlalchemy as sa
from alembic import op

revision = "0002_academic_groups"
down_revision = "0001_foundation"
branch_labels = None
depends_on = None
SCHEMA = "studgroup_product"


def upgrade() -> None:
    op.execute(f"CREATE SCHEMA {SCHEMA}")
    op.create_table(
        "institutions",
        sa.Column("id", sa.String(32, collation="C"), primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), nullable=False),
        sa.CheckConstraint("length(id) BETWEEN 1 AND 32", name="ck_institution_id"),
        schema=SCHEMA,
    )
    op.create_table(
        "academic_groups",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("institution_id", sa.String(32, collation="C"), nullable=False),
        sa.Column("normalized_group_code", sa.String(64, collation="C"), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default=sa.text("'pending_chat_connection'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["institution_id"], [f"{SCHEMA}.institutions.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("institution_id", "normalized_group_code", name="uq_academic_group_key"),
        sa.CheckConstraint("length(normalized_group_code) BETWEEN 1 AND 64", name="ck_academic_group_code"),
        sa.CheckConstraint(
            "status IN ('pending_chat_connection', 'active', 'connection_lost', 'archived')",
            name="ck_academic_group_status",
        ),
        schema=SCHEMA,
    )
    op.bulk_insert(
        sa.table("institutions", sa.column("id", sa.String), sa.column("name", sa.String),
                 sa.column("is_enabled", sa.Boolean), schema=SCHEMA),
        [{"id": "ranepa", "name": "РАНХиГС", "is_enabled": True}],
    )
    op.execute(f"REVOKE ALL ON SCHEMA {SCHEMA} FROM PUBLIC")
    op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA {SCHEMA} FROM PUBLIC")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
            REVOKE ALL ON SCHEMA studgroup_product FROM anon;
            REVOKE ALL ON ALL TABLES IN SCHEMA studgroup_product FROM anon;
          END IF;
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
            REVOKE ALL ON SCHEMA studgroup_product FROM authenticated;
            REVOKE ALL ON ALL TABLES IN SCHEMA studgroup_product FROM authenticated;
          END IF;
        END $$;
    """)


def downgrade() -> None:
    # Only the disposable migration round trip is authorized.
    op.drop_table("academic_groups", schema=SCHEMA)
    op.drop_table("institutions", schema=SCHEMA)
    op.execute(f"DROP SCHEMA {SCHEMA}")
