"""Shared group create-or-get; no user identifiers cross into PostgreSQL."""

from time import monotonic
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from studgroup_api.domain.academic_group import (
    Institution,
    normalize_group_code,
    valid_institution_id,
)
from studgroup_api.domain.health import DependencyUnavailable
from studgroup_api.domain.registration import AcademicGroup, RegistrationCode, RegistrationError
from studgroup_api.storage.academic_group_models import AcademicGroupRow, InstitutionRow
from studgroup_api.storage.bootstrap_pg import enqueue_public
from studgroup_api.storage.database import Database


def require_time(deadline: float) -> None:
    if monotonic() >= deadline:
        raise DependencyUnavailable()


def configure_phase(session: Session, deadline: float) -> None:
    require_time(deadline)
    # Fixed existing pool/connect timeouts; cap SQL/lock timeouts after checkout.
    timeout = f"{max(1, min(3000, int((deadline - monotonic()) * 1000)))}ms"
    session.execute(text(
        "SELECT set_config('statement_timeout', :timeout, true), "
        "set_config('lock_timeout', :timeout, true)"
    ), {"timeout": timeout})
    require_time(deadline)


class AcademicGroupCatalog:
    def __init__(self, database: Database) -> None:
        self.database = database

    def institutions(self, *, deadline: float) -> tuple[Institution, ...]:
        require_time(deadline)
        try:
            with self.database.transaction() as session:
                configure_phase(session, deadline)
                rows = session.scalars(
                    select(InstitutionRow).where(InstitutionRow.is_enabled.is_(True)).order_by(InstitutionRow.id)
                ).all()
                result = tuple(Institution(row.id, row.name) for row in rows)
            require_time(deadline)
            return result
        except (SQLAlchemyError, TimeoutError):
            raise DependencyUnavailable() from None

    def resolve(self, institution_id: str, code: str, *, deadline: float) -> AcademicGroup:
        require_time(deadline)
        if not valid_institution_id(institution_id) or normalize_group_code(code) != code:
            raise RuntimeError("Noncanonical catalog key")
        try:
            with self.database.transaction() as session:
                configure_phase(session, deadline)
                institution = session.scalar(
                    select(InstitutionRow).where(InstitutionRow.id == institution_id).with_for_update(read=True)
                )
                if institution is None or not institution.is_enabled:
                    raise RegistrationError(RegistrationCode.INSTITUTION_NOT_SUPPORTED)
                require_time(deadline)
                row = session.execute(
                    insert(AcademicGroupRow).values(
                        id=uuid4(), institution_id=institution_id, normalized_group_code=code,
                    ).on_conflict_do_nothing(
                        constraint="uq_academic_group_key",
                    ).returning(
                        AcademicGroupRow.id, AcademicGroupRow.institution_id,
                        AcademicGroupRow.normalized_group_code, AcademicGroupRow.status,
                    )
                ).one_or_none()
                # Separate READ COMMITTED statement sees the committed winner.
                if row is None:
                    require_time(deadline)
                    row = session.execute(
                        select(AcademicGroupRow.id, AcademicGroupRow.institution_id,
                               AcademicGroupRow.normalized_group_code, AcademicGroupRow.status)
                        .where(AcademicGroupRow.institution_id == institution_id,
                               AcademicGroupRow.normalized_group_code == code)
                    ).one_or_none()
                if row is None:
                    raise DependencyUnavailable()
                if row.status == "archived":
                    raise RegistrationError(RegistrationCode.GROUP_UNAVAILABLE)
                if row.status not in {"pending_chat_connection", "active", "connection_lost"}:
                    raise RuntimeError("Invalid catalog status")
                if row.institution_id != institution_id or row.normalized_group_code != code:
                    raise RuntimeError("Invalid catalog key")
                # Shared group and its initial task commit together; repeat joins reuse it.
                enqueue_public(session, row.id)
                result = AcademicGroup(row.id, row.institution_id, row.normalized_group_code)
                require_time(deadline)
            # Return only after confirmed COMMIT.
            require_time(deadline)
            return result
        except (SQLAlchemyError, TimeoutError):
            raise DependencyUnavailable() from None
