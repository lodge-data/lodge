"""Extraction batch runner: batch-row claim/ownership + progress persistence.

Split out of ``runner.py``; see that module for the runner overview.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, or_, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.knowledge.ontology_extraction_batches import (
    BATCH_DOCUMENT_FAILED,
    BATCH_DOCUMENT_SKIPPED,
    BATCH_DOCUMENT_SUCCEEDED,
    BATCH_STATUS_QUEUED,
    BATCH_STATUS_RUNNING,
    OntologyExtractionBatch,
)
from backend.modules.ontology.extraction_batch.runner_config import (
    STALE_HEARTBEAT_SECONDS,
    SessionFactory,
    _BatchRunConfig,
    _Claim,
    _DocOutcome,
    _heartbeat_fresh,
)

logger = logging.getLogger(__name__)

_UNSET = object()
DISPATCH_RESERVATION_SECONDS = 300


def _in_scope_sql(table: str) -> str:
    """Rows of ``table`` owned by the scope bound to ``:project_branch_id``."""

    return same_scope_sql("project_branch_id", ":project_branch_id", left_table=table)


def _claim_batch(
    session_factory: SessionFactory,
    batch_id: uuid.UUID,
    token: uuid.UUID,
    now: datetime,
    recovery_dispatch_token: uuid.UUID | None = None,
) -> _Claim | None:
    """Atomically fence the batch to ``token`` and return the state to drain it.

    Under a row lock, a batch is claimable only when it is ``queued`` or a
    ``running`` batch whose heartbeat went stale (its runner crashed). Any other
    state (paused, terminal, or running with a fresh heartbeat) means another
    live runner owns it or an operator paused/cancelled it, so we return ``None``
    and never drain.
    """
    with session_factory() as session:
        row = (
            session.execute(
                text(
                    f"""
                SELECT status, started_at, heartbeat_at, config, scope_kind,
                       project_id, tenant_id, document_ids, rate_limit_hits,
                       dispatch_reservation_token, dispatch_reserved_until
                FROM ontology_extraction_batches
                WHERE id = :id
                  AND {_in_scope_sql("ontology_extraction_batches")}
                FOR UPDATE
                """
                ),
                {
                    "id": batch_id,
                    "project_branch_id": current_project_branch_id(),
                },
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            logger.info("extraction batch %s no longer exists", batch_id)
            return None
        status = row["status"]
        reserved_token = row["dispatch_reservation_token"]
        reserved_until = row["dispatch_reserved_until"]
        live_reservation = (
            reserved_token is not None
            and reserved_until is not None
            and reserved_until > now
        )
        if status == BATCH_STATUS_QUEUED and reserved_token is not None:
            if not live_reservation or recovery_dispatch_token != reserved_token:
                return None
        elif recovery_dispatch_token is not None:
            return None
        elif status != BATCH_STATUS_QUEUED and not (
            status == BATCH_STATUS_RUNNING
            and not _heartbeat_fresh(row["heartbeat_at"], now)
        ):
            return None
        first_run = row["started_at"] is None
        session.execute(
            text(
                f"""
                UPDATE ontology_extraction_batches
                SET status = :running,
                    runner_token = :token,
                    dispatch_reservation_token = NULL,
                    dispatch_reserved_until = NULL,
                    heartbeat_at = now(),
                    started_at = COALESCE(started_at, now()),
                    last_error = NULL
                WHERE id = :id
                  AND {_in_scope_sql("ontology_extraction_batches")}
                """
            ),
            {
                "running": BATCH_STATUS_RUNNING,
                "token": token,
                "id": batch_id,
                "project_branch_id": current_project_branch_id(),
            },
        )
        session.commit()
        return _Claim(
            config=_BatchRunConfig.from_snapshot(row["config"]),
            scope_kind=row["scope_kind"],
            project_id=row["project_id"],
            tenant_id=row["tenant_id"],
            selected_ids=[uuid.UUID(str(value)) for value in (row["document_ids"] or [])],
            first_run=first_run,
            base_rate_limit_hits=int(row["rate_limit_hits"] or 0),
        )


def reserve_extraction_batch_recovery(
    session: Session,
    *,
    batch_id: uuid.UUID,
    reservation_token: uuid.UUID,
) -> bool:
    """Atomically reserve one recovery delivery, suppressing scheduler duplicates."""

    now = datetime.now(timezone.utc)
    row = session.exec(
        select(OntologyExtractionBatch)
        .where(col(OntologyExtractionBatch.id) == batch_id)
        .with_for_update()
    ).one_or_none()
    if row is None or row.status not in {BATCH_STATUS_QUEUED, BATCH_STATUS_RUNNING}:
        session.rollback()
        return False
    if row.dispatch_reserved_until is not None and row.dispatch_reserved_until > now:
        session.rollback()
        return False
    if row.status == BATCH_STATUS_RUNNING and _heartbeat_fresh(row.heartbeat_at, now):
        session.rollback()
        return False
    row.status = BATCH_STATUS_QUEUED
    # Fence the abandoned runner immediately, before the replacement message
    # can be admitted. Its later progress/terminal writes use the old token.
    row.runner_token = reservation_token
    row.dispatch_reservation_token = reservation_token
    row.dispatch_reserved_until = now + timedelta(seconds=DISPATCH_RESERVATION_SECONDS)
    row.recovery_dispatch_count += 1
    session.add(row)
    session.commit()
    return True


def _status_counts(session: Session, batch_id: uuid.UUID) -> tuple[int, int, int]:
    """Recompute (succeeded, failed, skipped) from the child rows -- the source
    of truth, so a doc that failed then succeeds on resume counts once."""
    rows = session.execute(
        text(
            f"""
            SELECT status, count(*)::bigint AS n
            FROM ontology_extraction_batch_documents
            WHERE batch_id = :id
              AND {_in_scope_sql("ontology_extraction_batch_documents")}
            GROUP BY status
            """
        ),
        {
            "id": batch_id,
            "project_branch_id": current_project_branch_id(),
        },
    ).all()
    counts = {status: int(n) for status, n in rows}
    return (
        counts.get(BATCH_DOCUMENT_SUCCEEDED, 0),
        counts.get(BATCH_DOCUMENT_FAILED, 0),
        counts.get(BATCH_DOCUMENT_SKIPPED, 0),
    )


def _done_document_ids(session: Session, batch_id: uuid.UUID) -> set[uuid.UUID]:
    """Documents already finished (succeeded/skipped) -> excluded from pending on
    resume. Failed documents are absent, so they are re-attempted."""
    rows = session.execute(
        text(
            f"""
            SELECT document_id
            FROM ontology_extraction_batch_documents
            WHERE batch_id = :id AND status IN (:succeeded, :skipped)
              AND {_in_scope_sql("ontology_extraction_batch_documents")}
            """
        ),
        {
            "id": batch_id,
            "succeeded": BATCH_DOCUMENT_SUCCEEDED,
            "skipped": BATCH_DOCUMENT_SKIPPED,
            "project_branch_id": current_project_branch_id(),
        },
    ).all()
    return {row[0] for row in rows}


def _record_documents(
    session_factory: SessionFactory,
    batch_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    outcomes: list[_DocOutcome],
) -> None:
    """UPSERT one child row per completed document with its terminal status.

    Keyed on ``(batch_id, document_id)`` so a re-attempt overwrites the prior
    status (e.g. failed -> succeeded) instead of appending a duplicate. One
    single-row write per document keeps total writes O(N), not O(N^2)."""
    if not outcomes:
        return
    with session_factory() as session:
        for outcome in outcomes:
            session.execute(
                text(
                    """
                INSERT INTO ontology_extraction_batch_documents
                        (id, batch_id, tenant_id, project_branch_id,
                         document_id, status,
                         created_at, updated_at)
                    VALUES
                        (gen_random_uuid(), :batch_id, :tenant_id,
                         :project_branch_id, :document_id,
                         :status, now(), now())
                    ON CONFLICT (batch_id, document_id, project_branch_id)
                    DO UPDATE SET status = EXCLUDED.status, updated_at = now()
                    """
                ),
                {
                    "batch_id": batch_id,
                    "tenant_id": tenant_id,
                    "project_branch_id": current_project_branch_id(),
                    "document_id": outcome.document_id,
                    "status": outcome.status,
                },
            )
        session.commit()


def _flush_progress(
    session_factory: SessionFactory,
    batch_id: uuid.UUID,
    token: uuid.UUID,
    *,
    now: datetime,
    rate_limit_hits: int,
    status: str | None = None,
    mark_completed: bool = False,
    total_documents: int | None = None,
    last_error: Any = _UNSET,
) -> bool:
    """Persist the batch's derived counters + a heartbeat, optionally
    transitioning the lifecycle. Gated on ``runner_token = :token``: returns
    ``False`` when we no longer own the batch (a fresher runner took it over), so
    the caller stops instead of double-draining."""
    with session_factory() as session:
        succeeded, failed, skipped = _status_counts(session, batch_id)
        assignments = [
            "succeeded = :succeeded",
            "failed = :failed",
            "skipped = :skipped",
            "rate_limit_hits = :rate_limit_hits",
            "heartbeat_at = :now",
        ]
        params: dict[str, Any] = {
            "batch_id": batch_id,
            "token": token,
            "succeeded": succeeded,
            "failed": failed,
            "skipped": skipped,
            "rate_limit_hits": rate_limit_hits,
            "now": now,
            "project_branch_id": current_project_branch_id(),
        }
        if total_documents is not None:
            assignments.append("total_documents = :total_documents")
            params["total_documents"] = total_documents
        if status is not None:
            assignments.append("status = :status")
            params["status"] = status
        if mark_completed:
            assignments.append("completed_at = :now")
        if last_error is not _UNSET:
            assignments.append("last_error = :last_error")
            params["last_error"] = last_error
        result = session.execute(
            text(
                "UPDATE ontology_extraction_batches SET "
                + ", ".join(assignments)
                + " WHERE id = :batch_id AND runner_token = :token"
                + f" AND {_in_scope_sql('ontology_extraction_batches')}"
            ),
            params,
        )
        session.commit()
        return bool(result.rowcount)


def _read_wave_state(
    session_factory: SessionFactory, batch_id: uuid.UUID, token: uuid.UUID
) -> tuple[str | None, bool, dict[str, Any]]:
    """Cheap per-wave check, one query: the current status (for pause/cancel),
    whether we still own the batch (``runner_token == token``), and the live
    config snapshot (an operator may PATCH ``concurrency`` / ``rate_limit_stop``
    mid-run, and the runner honors the edit at its next wave)."""
    with session_factory() as session:
        row = session.execute(
            text(
                "SELECT status, runner_token, config "
                "FROM ontology_extraction_batches WHERE id = :id "
                f"AND {_in_scope_sql('ontology_extraction_batches')}"
            ),
            {
                "id": batch_id,
                "project_branch_id": current_project_branch_id(),
            },
        ).one_or_none()
        if row is None:
            return None, False, {}
        return row[0], row[1] == token, dict(row[2] or {})


def reclaimable_extraction_batch_ids(
    session: Session,
    *,
    limit: int = 20,
) -> list[uuid.UUID]:
    """Return queued or abandoned extraction batches in the selected branch."""

    now = datetime.now(timezone.utc)
    heartbeat_cutoff = now - timedelta(seconds=STALE_HEARTBEAT_SECONDS)
    queued_cutoff = now - timedelta(minutes=1)
    return list(
        session.exec(
            select(col(OntologyExtractionBatch.id))
            .where(
                or_(
                    (col(OntologyExtractionBatch.status) == BATCH_STATUS_QUEUED)
                    & (col(OntologyExtractionBatch.created_at) < queued_cutoff),
                    (col(OntologyExtractionBatch.status) == BATCH_STATUS_RUNNING)
                    & or_(
                        col(OntologyExtractionBatch.heartbeat_at).is_(None),
                        col(OntologyExtractionBatch.heartbeat_at) < heartbeat_cutoff,
                    ),
                )
            )
            .order_by(col(OntologyExtractionBatch.created_at))
            .limit(limit)
        ).all()
    )


__all__ = [
    "DISPATCH_RESERVATION_SECONDS",
    "_claim_batch",
    "_status_counts",
    "_done_document_ids",
    "_record_documents",
    "_flush_progress",
    "_read_wave_state",
    "reclaimable_extraction_batch_ids",
    "reserve_extraction_batch_recovery",
]
