"""Shared durable initial preparation queue."""
import sqlalchemy as sa
from alembic import op

revision = "0004_registration_bootstrap"
down_revision = "0003_telegram_connection"
branch_labels = None
depends_on = None
SCHEMA = "studgroup_product"


def upgrade() -> None:
    op.create_table(
        "public_bootstrap_jobs",
        sa.Column("group_id", sa.Uuid(), primary_key=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("stage", sa.String(24), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_token", sa.String(36), nullable=False),
        sa.Column("error_code", sa.String(48), nullable=False),
        sa.Column("data_revision", sa.String(128), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["group_id"], [f"{SCHEMA}.academic_groups.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("attempts >= 0 AND attempts <= 5", name="ck_bootstrap_attempts"),
        sa.CheckConstraint("status IN ('queued','running','retry_wait','succeeded','failed')", name="ck_bootstrap_status"),
        schema=SCHEMA,
    )
    op.execute(f"REVOKE ALL ON {SCHEMA}.public_bootstrap_jobs FROM PUBLIC")
    op.execute("""
        INSERT INTO studgroup_product.public_bootstrap_jobs
          (group_id,status,stage,attempts,priority,available_at,lease_until,
           lease_token,error_code,data_revision,updated_at)
        SELECT id,'queued','waiting',0,100,now(),now(),'','','',now()
        FROM studgroup_product.academic_groups WHERE status <> 'archived'
        ON CONFLICT (group_id) DO NOTHING
    """)


def downgrade() -> None:
    op.drop_table("public_bootstrap_jobs", schema=SCHEMA)
