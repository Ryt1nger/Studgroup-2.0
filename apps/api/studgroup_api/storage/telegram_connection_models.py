"""Agent 06 metadata only; shared Alembic imports are owned by Agent 00/04."""
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    String,
    Table,
    Uuid,
    text,
)

from studgroup_api.storage.database import Base

SCHEMA = "studgroup_product"
INSTALLATION_CHECK = (
    "installation IN ('active', 'removed', 'insufficient_permissions', 'connection_lost')"
)

telegram_chat_observations = Table(
    "telegram_chat_observations",
    Base.metadata,
    Column("chat_id", BigInteger, primary_key=True, autoincrement=False),
    Column("epoch", BigInteger, nullable=False, server_default=text("0")),
    CheckConstraint("chat_id < 0"),
    CheckConstraint("epoch >= 0"),
    schema=SCHEMA,
)
telegram_group_connections = Table(
    "telegram_group_connections",
    Base.metadata,
    Column("group_id", Uuid, ForeignKey(f"{SCHEMA}.academic_groups.id", ondelete="RESTRICT"),
           primary_key=True),
    Column("chat_id", BigInteger,
           ForeignKey(f"{SCHEMA}.telegram_chat_observations.chat_id", ondelete="RESTRICT"),
           nullable=False, unique=True),
    Column("operation_id", Uuid, nullable=False, unique=True),
    Column("binding_revision", BigInteger, nullable=False),
    Column("installation", String(32), nullable=False),
    Column("verified_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("binding_revision > 0"),
    CheckConstraint(INSTALLATION_CHECK),
    schema=SCHEMA,
)
telegram_applied_events = Table(
    "telegram_applied_events",
    Base.metadata,
    Column("operation_id", Uuid, primary_key=True),
    Column("chat_id", BigInteger,
           ForeignKey(f"{SCHEMA}.telegram_chat_observations.chat_id", ondelete="RESTRICT"),
           nullable=False),
    Column("installation", String(32), nullable=True),
    CheckConstraint(INSTALLATION_CHECK),
    schema=SCHEMA,
)

telegram_binding_rejections = Table(
    "telegram_binding_rejections",
    Base.metadata,
    Column("operation_id", Uuid, primary_key=True),
    Column("group_id", Uuid, ForeignKey(f"{SCHEMA}.academic_groups.id", ondelete="RESTRICT"),
           nullable=False),
    Column("chat_id", BigInteger,
           ForeignKey(f"{SCHEMA}.telegram_chat_observations.chat_id", ondelete="RESTRICT"),
           nullable=False),
    Column("reason", String(48), nullable=False),
    CheckConstraint("reason IN ('telegram_connection_expired', 'telegram_chat_conflict')"),
    schema=SCHEMA,
)
