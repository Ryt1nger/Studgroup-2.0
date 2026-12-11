"""Initialize Alembic revision history without product tables."""

revision = "0001_foundation"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The migration history itself is the only persistent schema in this task.
    pass


def downgrade() -> None:
    # No product schema or data to remove.
    pass
