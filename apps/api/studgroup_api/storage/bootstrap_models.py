"""Shared initial task only. No user identifiers in PostgreSQL."""

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Table,
    Text,
    Uuid,
)

from studgroup_api.storage.database import Base

SCHEMA = "studgroup_product"
public_bootstrap_jobs = Table(
    "public_bootstrap_jobs",
    Base.metadata,
    Column("group_id", Uuid, ForeignKey(f"{SCHEMA}.academic_groups.id", ondelete="RESTRICT"), primary_key=True),
    Column("status", String(24), nullable=False),
    Column("stage", String(24), nullable=False),
    Column("attempts", Integer, nullable=False),
    Column("priority", Integer, nullable=False),
    Column("available_at", DateTime(timezone=True), nullable=False),
    Column("lease_until", DateTime(timezone=True), nullable=False),
    Column("lease_token", String(36), nullable=False),
    Column("error_code", String(48), nullable=False),
    Column("data_revision", String(128), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("attempts >= 0 AND attempts <= 5", name="ck_bootstrap_attempts"),
    CheckConstraint("status IN ('queued','running','retry_wait','succeeded','failed')", name="ck_bootstrap_status"),
    schema=SCHEMA,
)

public_schedule = Table(
    "public_schedule", Base.metadata,
    Column("group_id", Uuid, ForeignKey(f"{SCHEMA}.academic_groups.id", ondelete="RESTRICT"), primary_key=True),
    Column("period", String(10), primary_key=True),
    Column("revision", String(128), nullable=False),
    Column("payload", Text, nullable=False),
    Column("observed_at", DateTime(timezone=True), nullable=False),
    schema=SCHEMA,
)
