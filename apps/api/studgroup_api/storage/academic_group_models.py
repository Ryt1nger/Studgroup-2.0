"""Shared product catalog; no user or membership data."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from studgroup_api.storage.database import Base

SCHEMA = "studgroup_product"


class InstitutionRow(Base):
    __tablename__ = "institutions"
    __table_args__ = (
        CheckConstraint("length(id) BETWEEN 1 AND 32", name="ck_institution_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[str] = mapped_column(String(32, collation="C"), primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)


class AcademicGroupRow(Base):
    __tablename__ = "academic_groups"
    __table_args__ = (
        UniqueConstraint("institution_id", "normalized_group_code", name="uq_academic_group_key"),
        CheckConstraint("length(normalized_group_code) BETWEEN 1 AND 64", name="ck_academic_group_code"),
        CheckConstraint(
            "status IN ('pending_chat_connection', 'active', 'connection_lost', 'archived')",
            name="ck_academic_group_status",
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(32, collation="C"), ForeignKey(f"{SCHEMA}.institutions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    normalized_group_code: Mapped[str] = mapped_column(String(64, collation="C"), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'pending_chat_connection'"),
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
