"""Idempotent shared queue and fenced leases on the common PG transaction."""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from studgroup_api.adapters.admin_diagnostics import Code, public_run
from studgroup_api.domain.bootstrap import (
    LEASE_SECONDS,
    MAX_ATTEMPTS,
    PRIORITY,
    JobStage,
    JobStatus,
    JobView,
    PublicLease,
    PublicResult,
    PublicTask,
    retry_delay,
    validate_public,
)
from studgroup_api.domain.health import DependencyUnavailable
from studgroup_api.storage.database import Database


def enqueue_public(session: Session, group_id: UUID) -> None:
    inserted = session.execute(text("""
        INSERT INTO studgroup_product.public_bootstrap_jobs
          (group_id,status,stage,attempts,priority,available_at,lease_until,
           lease_token,error_code,data_revision,updated_at)
        VALUES (:group,'queued','waiting',0,:priority,now(),now(),'','','',now())
        ON CONFLICT (group_id) DO UPDATE SET status='queued', stage='waiting',
            attempts=0,available_at=now(),updated_at=now(),error_code='',data_revision=''
        WHERE public_bootstrap_jobs.status='succeeded' AND NOT EXISTS (
            SELECT 1 FROM studgroup_product.public_schedule s
            WHERE s.group_id=:group AND s.revision=public_bootstrap_jobs.data_revision
              AND s.observed_at >= now() - interval '24 hours'
              AND s.period <= CAST(timezone('Europe/Moscow',now()) AS date)::text
              AND (CAST(s.payload AS jsonb)->'period'->>1) >= CAST(timezone('Europe/Moscow',now()) AS date)::text
        )
        RETURNING group_id
    """), {"group": group_id, "priority": PRIORITY})
    if inserted.scalar_one_or_none() is not None:
        session.info.setdefault("sg_notices", []).append((Code.PUBLIC_SCHEDULE_QUEUED, public_run(group_id)))


class PublicQueue:
    def __init__(self, database: Database, *, allowed_groups: Callable[[], frozenset[UUID]] | None = None,
                 require_payload: bool = False) -> None:
        self.database = database
        self.allowed_groups = allowed_groups
        self.require_payload = require_payload

    def ensure(self, group_id: UUID) -> None:
        try:
            with self.database.transaction() as session:
                exists = session.execute(text("""
                    SELECT 1 FROM studgroup_product.academic_groups
                    WHERE id=:group AND status <> 'archived'
                """), {"group": group_id}).first()
                if exists is None:
                    raise DependencyUnavailable()
                enqueue_public(session, group_id)
        except SQLAlchemyError:
            raise DependencyUnavailable() from None

    def snapshot(self, group_id: UUID) -> tuple[JobView, str]:
        try:
            with self.database.transaction() as session:
                row = session.execute(text("""
                    SELECT j.status,j.stage,j.attempts,j.error_code,j.data_revision,
                        EXISTS (SELECT 1 FROM studgroup_product.public_schedule s
                                WHERE s.group_id=j.group_id AND s.revision=j.data_revision) AS materialized
                    FROM studgroup_product.public_bootstrap_jobs j
                    JOIN studgroup_product.academic_groups g ON g.id=j.group_id
                    WHERE j.group_id=:group AND g.status <> 'archived'
                """), {"group": group_id}).mappings().one_or_none()
                if row is None:
                    return JobView(), ""
                if self.require_payload and row["status"] == "succeeded" and not row["materialized"]:
                    return JobView(), ""
                return JobView(
                    JobStatus(row["status"]), JobStage(row["stage"]),
                    int(row["attempts"]), row["error_code"] or None,
                ), str(row["data_revision"])
        except SQLAlchemyError:
            raise DependencyUnavailable() from None

    def claim(self, now: datetime | None = None) -> PublicLease | None:
        now = now or datetime.now(UTC)
        allowed = self.allowed_groups() if self.allowed_groups is not None else None
        if allowed is not None and not allowed:
            return None
        scope = " AND group_id IN :allowed" if allowed is not None else ""
        claim_scope = " AND j.group_id IN :allowed" if allowed is not None else ""
        args: dict[str, Any] = {"now": now, "max": MAX_ATTEMPTS}
        if allowed is not None:
            args["allowed"] = tuple(sorted(allowed))
        def scoped(sql: str) -> Any:
            statement = text(sql)
            return statement.bindparams(bindparam("allowed", expanding=True)) if allowed is not None else statement
        try:
            with self.database.transaction() as session:
                # A crash on the last allowed attempt becomes a terminal error.
                session.execute(scoped("""
                    UPDATE studgroup_product.public_bootstrap_jobs
                    SET status='failed',stage='done',error_code='lease_expired',
                        lease_token='',updated_at=:now
                    WHERE status='running' AND lease_until<=:now AND attempts>=:max
                """ + scope), args)
                row = session.execute(scoped("""
                    SELECT j.group_id,j.attempts,g.institution_id,g.normalized_group_code
                    FROM studgroup_product.public_bootstrap_jobs j
                    JOIN studgroup_product.academic_groups g ON g.id=j.group_id
                    WHERE g.status <> 'archived' AND j.attempts<:max
                      AND ((j.status IN ('queued','retry_wait') AND j.available_at<=:now)
                           OR (j.status='running' AND j.lease_until<=:now))
                """ + claim_scope + """
                    ORDER BY j.priority DESC,j.available_at,j.group_id
                    LIMIT 1 FOR UPDATE OF j SKIP LOCKED
                """), args).mappings().one_or_none()
                if row is None:
                    return None
                token = uuid4()
                attempts = int(row["attempts"]) + 1
                session.execute(text("""
                    UPDATE studgroup_product.public_bootstrap_jobs
                    SET status='running',stage='collecting',attempts=:attempts,
                        lease_until=:until,lease_token=:token,error_code='',updated_at=:now
                    WHERE group_id=:group
                """), {"attempts": attempts, "until": now + timedelta(seconds=LEASE_SECONDS),
                       "token": str(token), "now": now, "group": row["group_id"]})
                return PublicLease(PublicTask(
                    UUID(str(row["group_id"])), row["institution_id"], row["normalized_group_code"],
                ), token, attempts)
        except SQLAlchemyError:
            raise DependencyUnavailable() from None

    def _finish(
        self, lease: PublicLease, values: dict[str, Any], now: datetime, payload: str = "",
    ) -> bool:
        try:
            with self.database.transaction() as session:
                result = session.execute(text("""
                    UPDATE studgroup_product.public_bootstrap_jobs
                    SET status=:status,stage=:stage,error_code=:error,
                        data_revision=:revision,available_at=:available,updated_at=:now,lease_token=''
                    WHERE group_id=:group AND status='running' AND lease_token=:token
                      AND lease_until>:now AND attempts=:attempts
                    RETURNING group_id
                """), {**values, "now": now, "group": lease.task.group_id,
                       "token": str(lease.token), "attempts": lease.attempts})
                if result.scalar_one_or_none() is None:
                    return False
                if payload:
                    session.execute(text("""
                        INSERT INTO studgroup_product.public_schedule (group_id,period,revision,payload,observed_at)
                        VALUES (:group,:period,:rev,:data,:now) ON CONFLICT (group_id,period) DO UPDATE
                        SET revision=excluded.revision,payload=excluded.payload,observed_at=excluded.observed_at
                    """), {"group": lease.task.group_id, "rev": values["revision"], "data": payload, "period": json.loads(payload)["period"][0], "now": now})
                return True
        except SQLAlchemyError:
            raise DependencyUnavailable() from None

    def renew(self, lease: PublicLease, waiting: bool = False) -> bool:
        instant = datetime.now(UTC)
        with self.database.transaction() as session:
            return session.execute(text("""
                UPDATE studgroup_product.public_bootstrap_jobs
                SET lease_until=:until,updated_at=:now,stage=:stage
                WHERE group_id=:group AND status='running' AND lease_token=:token
                  AND lease_until>:now AND attempts=:attempts AND stage <> 'persisting'
                RETURNING group_id
            """), {"until": instant + timedelta(seconds=LEASE_SECONDS), "now": instant,
                   "stage": "waiting" if waiting else "collecting", "group": lease.task.group_id,
                   "token": str(lease.token), "attempts": lease.attempts}).scalar_one_or_none() is not None

    def persisting(self, lease: PublicLease, now: datetime | None = None) -> bool:
        instant = now or datetime.now(UTC)
        try:
            with self.database.transaction() as session:
                row = session.execute(text("""
                    UPDATE studgroup_product.public_bootstrap_jobs
                    SET stage='persisting',updated_at=:now
                    WHERE group_id=:group AND status='running' AND lease_token=:token
                      AND lease_until>:now AND attempts=:attempts
                    RETURNING group_id
                """), {"now": instant, "group": lease.task.group_id,
                       "token": str(lease.token), "attempts": lease.attempts})
                return row.scalar_one_or_none() is not None
        except SQLAlchemyError:
            raise DependencyUnavailable() from None

    def succeed(self, lease: PublicLease, result: PublicResult, now: datetime | None = None) -> bool:
        validate_public(result, lease.task, require_payload=self.require_payload)
        now = now or datetime.now(UTC)
        return self._finish(lease, {
            "status": "succeeded", "stage": "done", "error": "",
            "revision": result.data_revision, "available": now,
        }, now, result.payload)

    def fail(self, lease: PublicLease, code: str, retryable: bool, now: datetime | None = None) -> bool:
        now = now or datetime.now(UTC)
        retry = retryable and lease.attempts < MAX_ATTEMPTS
        return self._finish(lease, {
            "status": "retry_wait" if retry else "failed",
            "stage": "waiting" if retry else "done", "error": code, "revision": "",
            "available": now + timedelta(seconds=retry_delay(lease.attempts)) if retry else now,
        }, now)
