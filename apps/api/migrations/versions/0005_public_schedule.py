"""Public timetable snapshots. No account data."""
import sqlalchemy as sa
from alembic import op

revision = "0005_public_schedule"
down_revision = "0004_registration_bootstrap"
branch_labels = None
depends_on = None
SCHEMA = "studgroup_product"


def upgrade() -> None:
    op.create_table(
        "public_schedule",
        sa.Column("group_id", sa.Uuid(), primary_key=True),
        sa.Column("period", sa.String(10), primary_key=True),
        sa.Column("revision", sa.String(128), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["group_id"], [f"{SCHEMA}.academic_groups.id"], ondelete="RESTRICT"),
        schema=SCHEMA,
    )
    op.execute(f"REVOKE ALL ON {SCHEMA}.public_schedule FROM PUBLIC")


def downgrade() -> None:
    op.drop_table("public_schedule", schema=SCHEMA)
