"""Shared PG repository. No personal UUIDs, Telegram users, cookies or token digests."""
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Result
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import TextClause

from studgroup_api.application.telegram_connection import require
from studgroup_api.application.telegram_connection_budget import check_budget, remaining_seconds
from studgroup_api.domain.telegram_connection import (
    Binding,
    ConnectionCode,
    ConnectionError,
    Installation,
)
from studgroup_api.storage.database import Database


class PostgresTelegramGroups:
    def __init__(self, database: Database, clock: Callable[[], datetime]) -> None:
        self.database = database
        self.clock = clock

    @contextmanager
    def _transaction(self) -> Iterator[Session]:
        try:
            check_budget()
            with self.database.transaction() as session:
                yield session
                check_budget()
            check_budget()
        except SQLAlchemyError:
            # Includes ambiguous commit. Never classify arbitrary SQL failures as
            # terminal conflicts or report an unconfirmed mutation as success.
            raise ConnectionError(ConnectionCode.DEPENDENCY) from None

    def _execute(
        self, session: Session, statement: TextClause, params: dict[str, Any],
    ) -> Result[Any]:
        check_budget()
        milliseconds = int(remaining_seconds() * 1000)
        require(milliseconds > 0, ConnectionCode.DEPENDENCY)
        # Bound each SQL statement and lock wait by the remaining request budget.
        session.execute(text("SELECT set_config('statement_timeout', :ms, true), "
                             "set_config('lock_timeout', :ms, true)"), {"ms": str(milliseconds)})
        check_budget()
        result = session.execute(statement, params)
        check_budget()
        return result

    def _read(self, session: Session, group_id: UUID) -> Binding | None:
        row = self._execute(session, text("""
            SELECT c.group_id, c.chat_id, c.operation_id, c.binding_revision,
                   c.installation, o.epoch, g.status
            FROM studgroup_product.telegram_group_connections c
            JOIN studgroup_product.telegram_chat_observations o ON o.chat_id = c.chat_id
            JOIN studgroup_product.academic_groups g ON g.id = c.group_id
            WHERE c.group_id = :group_id
        """), {"group_id": group_id}).mappings().one_or_none()
        if row is None:
            return None
        try:
            value = Binding(
                UUID(str(row["group_id"])), int(row["chat_id"]), UUID(str(row["operation_id"])),
                int(row["binding_revision"]), int(row["epoch"]), Installation(row["installation"]),
            )
        except (ValueError, TypeError):
            raise ConnectionError(ConnectionCode.DEPENDENCY) from None
        require(value.group_id == group_id and value.chat_id < 0 and value.revision > 0
                and value.epoch >= 0, ConnectionCode.DEPENDENCY)
        expected = "active" if value.installation == Installation.ACTIVE else "connection_lost"
        require(row["status"] == expected, ConnectionCode.DEPENDENCY)
        return value

    def _lock_chat(self, session: Session, chat_id: int) -> int:
        require(-(1 << 52) < chat_id < 0, ConnectionCode.CHAT_CONFLICT)
        self._execute(session, text("""
            INSERT INTO studgroup_product.telegram_chat_observations (chat_id)
            VALUES (:chat_id) ON CONFLICT (chat_id) DO NOTHING
        """), {"chat_id": chat_id})
        value = self._execute(session, text("""
            SELECT epoch FROM studgroup_product.telegram_chat_observations
            WHERE chat_id = :chat_id FOR UPDATE
        """), {"chat_id": chat_id}).scalar_one()
        require(type(value) is int and value >= 0, ConnectionCode.DEPENDENCY)
        return int(value)

    def _lock_group(self, session: Session, group_id: UUID) -> str:
        value = self._execute(session, text("""
            SELECT status FROM studgroup_product.academic_groups
            WHERE id = :group_id FOR UPDATE
        """), {"group_id": group_id}).scalar_one_or_none()
        require(isinstance(value, str) and value in {
            "pending_chat_connection", "active", "connection_lost",
        }, ConnectionCode.CHAT_CONFLICT)
        return str(value)

    def binding(self, group_id: UUID) -> Binding | None:
        with self._transaction() as session:
            return self._read(session, group_id)

    def binding_by_chat(self, chat_id: int) -> Binding | None:
        with self._transaction() as session:
            group = self._execute(session, text("""
                SELECT group_id FROM studgroup_product.telegram_group_connections
                WHERE chat_id = :chat_id
            """), {"chat_id": chat_id}).scalar_one_or_none()
            return None if group is None else self._read(session, UUID(str(group)))

    def epoch(self, chat_id: int) -> int:
        with self._transaction() as session:
            value = self._execute(session, text("""
                SELECT epoch FROM studgroup_product.telegram_chat_observations
                WHERE chat_id = :chat_id
            """), {"chat_id": chat_id}).scalar_one_or_none()
            return 0 if value is None else int(value)

    def bind(
        self, group_id: UUID, chat_id: int, operation_id: UUID, epoch: int,
        valid_until: datetime, *, allow_new: bool = True,
    ) -> Binding:
        with self._transaction() as session:
            result = self._bind_locked(
                session, group_id, chat_id, operation_id, epoch, valid_until, allow_new,
            )
        # Terminal refusal is returned only after its tombstone commits.
        if isinstance(result, ConnectionCode):
            raise ConnectionError(result)
        return result

    def _bind_locked(
        self, session: Session, group_id: UUID, chat_id: int, operation_id: UUID,
        epoch: int, valid_until: datetime, allow_new: bool,
    ) -> Binding | ConnectionCode:
        # Every mutator takes chat lock before group lock. Same-chat and
        # same-group conflicts serialize; unique constraints are final guards.
        current_epoch = self._lock_chat(session, chat_id)
        group_status = self._lock_group(session, group_id)
        existing = self._read(session, group_id)
        if existing is not None:
            require(
                existing.chat_id == chat_id and existing.operation_id == operation_id,
                ConnectionCode.CHAT_CONFLICT,
            )
            return existing  # exact committed operation, even past deadline
        rejected = self._execute(session, text("""
            SELECT group_id, chat_id, reason FROM studgroup_product.telegram_binding_rejections
            WHERE operation_id = :operation_id
        """), {"operation_id": operation_id}).mappings().one_or_none()
        if rejected is not None:
            require(str(rejected["group_id"]) == str(group_id) and rejected["chat_id"] == chat_id,
                    ConnectionCode.CHAT_CONFLICT)
            return ConnectionCode(rejected["reason"])
        reason: ConnectionCode | None = None
        if not allow_new or self.clock() >= valid_until:
            reason = ConnectionCode.EXPIRED
        elif group_status != "pending_chat_connection" or current_epoch != epoch:
            reason = ConnectionCode.CHAT_CONFLICT
        conflict = self._execute(session, text("""
            SELECT 1 FROM studgroup_product.telegram_group_connections
            WHERE chat_id = :chat_id OR operation_id = :operation_id
        """), {"chat_id": chat_id, "operation_id": operation_id}).first()
        if conflict is not None:
            reason = ConnectionCode.CHAT_CONFLICT
        if reason is not None:
            self._execute(session, text("""
                INSERT INTO studgroup_product.telegram_binding_rejections
                    (operation_id, group_id, chat_id, reason)
                VALUES (:operation_id, :group_id, :chat_id, :reason)
            """), {
                "operation_id": operation_id, "group_id": group_id, "chat_id": chat_id,
                "reason": reason.value,
            })
            return reason
        self._execute(session, text("""
            INSERT INTO studgroup_product.telegram_group_connections
                (group_id, chat_id, operation_id, binding_revision, installation, verified_at)
            VALUES (:group_id, :chat_id, :operation_id, 1, 'active', :now)
        """), {
            "group_id": group_id, "chat_id": chat_id, "operation_id": operation_id,
            "now": self.clock(),
        })
        self._execute(session, text("""
            UPDATE studgroup_product.academic_groups SET status = 'active' WHERE id = :group_id
        """), {"group_id": group_id})
        return Binding(group_id, chat_id, operation_id, 1, current_epoch, Installation.ACTIVE)

    def restore(self, binding: Binding, valid_until: datetime) -> Binding:
        with self._transaction() as session:
            epoch = self._lock_chat(session, binding.chat_id)
            self._lock_group(session, binding.group_id)
            current = self._read(session, binding.group_id)
            require(current == binding and epoch == binding.epoch, ConnectionCode.PENDING)
            require(self.clock() < valid_until, ConnectionCode.EXPIRED)
            self._execute(session, text("""
                UPDATE studgroup_product.telegram_group_connections
                SET installation = 'active', verified_at = :now WHERE group_id = :group_id
            """), {"now": self.clock(), "group_id": binding.group_id})
            self._execute(session, text("""
                UPDATE studgroup_product.academic_groups SET status = 'active' WHERE id = :group_id
            """), {"group_id": binding.group_id})
            return Binding(
                binding.group_id, binding.chat_id, binding.operation_id,
                binding.revision, epoch, Installation.ACTIVE,
            )

    def invalidate(
        self, chat_id: int, operation_id: UUID, installation: Installation | None,
    ) -> None:
        require(installation != Installation.ACTIVE, ConnectionCode.DEPENDENCY)
        with self._transaction() as session:
            self._lock_chat(session, chat_id)
            old = self._execute(session, text("""
                SELECT chat_id, installation FROM studgroup_product.telegram_applied_events
                WHERE operation_id = :operation_id
            """), {"operation_id": operation_id}).mappings().one_or_none()
            value = installation.value if installation is not None else None
            if old is not None:
                require(old["chat_id"] == chat_id and old["installation"] == value,
                        ConnectionCode.DEPENDENCY)
                return
            group_id = self._execute(session, text("""
                SELECT group_id FROM studgroup_product.telegram_group_connections
                WHERE chat_id = :chat_id
            """), {"chat_id": chat_id}).scalar_one_or_none()
            if group_id is not None:
                self._lock_group(session, UUID(str(group_id)))
                if installation is not None:
                    self._execute(session, text("""
                        UPDATE studgroup_product.telegram_group_connections
                        SET installation = :installation WHERE group_id = :group_id
                    """), {"installation": value, "group_id": group_id})
                    self._execute(session, text("""
                        UPDATE studgroup_product.academic_groups SET status = 'connection_lost'
                        WHERE id = :group_id
                    """), {"group_id": group_id})
            self._execute(session, text("""
                UPDATE studgroup_product.telegram_chat_observations SET epoch = epoch + 1
                WHERE chat_id = :chat_id
            """), {"chat_id": chat_id})
            self._execute(session, text("""
                INSERT INTO studgroup_product.telegram_applied_events
                    (operation_id, chat_id, installation)
                VALUES (:operation_id, :chat_id, :installation)
            """), {"operation_id": operation_id, "chat_id": chat_id, "installation": value})
