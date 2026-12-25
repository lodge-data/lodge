"""Persistence helpers for PITR restore drill runs."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session, col, select

from backend.core.ops.pitr_drill.types import VerifyResult
from backend.models.operations.pitr_restore_drills import (
    SOURCE_MANUAL,
    SOURCE_SCHEDULED,
    STATUS_CANCELLED,
    STATUS_FAILURE,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCESS,
    PitrRestoreDrill,
)

logger = logging.getLogger(__name__)

MAX_ERROR_TEXT = 8 * 1024


def record_drill_start(
    session: Session,
    *,
    actor_user_id: Optional[uuid.UUID],
    source: str,
    status: str = STATUS_RUNNING,
    target_time: Optional[datetime] = None,
    base_backup_name: Optional[str] = None,
) -> PitrRestoreDrill:
    """Insert a drill row up front so the run survives worker crashes."""
    if source not in (SOURCE_MANUAL, SOURCE_SCHEDULED):
        raise ValueError(f"invalid source {source!r}")
    if status not in (STATUS_QUEUED, STATUS_RUNNING):
        raise ValueError(f"invalid initial status {status!r}")
    row = PitrRestoreDrill(
        status=status,
        started_at=datetime.now(timezone.utc),
        target_time=target_time,
        base_backup_name=base_backup_name,
        progress_phase=status,
        progress_message=(
            "Drill is waiting for a worker."
            if status == STATUS_QUEUED
            else "Drill has started."
        ),
        progress_updated_at=datetime.now(timezone.utc),
        actor_user_id=actor_user_id,
        source=source,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def record_drill_progress(
    session: Session,
    drill_id: uuid.UUID,
    *,
    phase: str,
    message: str,
) -> None:
    """Persist a lightweight operator-facing checkpoint for a live drill."""
    row = session.get(PitrRestoreDrill, drill_id)
    if row is None:
        logger.error("pitr drill row %s vanished before progress update", drill_id)
        return
    if row.status == STATUS_CANCELLED:
        return
    row.progress_phase = phase[:64]
    row.progress_message = message[:MAX_ERROR_TEXT]
    row.progress_updated_at = datetime.now(timezone.utc)
    session.add(row)
    session.commit()


def claim_queued_drill(session: Session, drill_id: uuid.UUID) -> PitrRestoreDrill | None:
    """Move one queued drill to running."""
    row = session.exec(
        select(PitrRestoreDrill)
        .where(PitrRestoreDrill.id == drill_id)
        .where(PitrRestoreDrill.status == STATUS_QUEUED)
        .with_for_update(skip_locked=True)
    ).first()
    if row is None:
        return None
    row.status = STATUS_RUNNING
    row.progress_phase = "worker_claimed"
    row.progress_message = "Worker claimed the PITR restore drill."
    row.progress_updated_at = datetime.now(timezone.utc)
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def cancel_drill(
    session: Session,
    drill_id: uuid.UUID,
    *,
    message: str = "PITR restore drill cancelled by an administrator.",
) -> PitrRestoreDrill | None:
    """Move a queued/running drill to the cancelled terminal state."""
    row = session.exec(
        select(PitrRestoreDrill)
        .where(PitrRestoreDrill.id == drill_id)
        .where(col(PitrRestoreDrill.status).in_([STATUS_QUEUED, STATUS_RUNNING]))
        .with_for_update(skip_locked=True)
    ).first()
    if row is None:
        return None
    now = datetime.now(timezone.utc)
    row.status = STATUS_CANCELLED
    row.finished_at = now
    row.progress_phase = "cancelled"
    row.progress_message = message[:MAX_ERROR_TEXT]
    row.progress_updated_at = now
    row.error_text = message[:MAX_ERROR_TEXT]
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def record_drill_finish(
    session: Session,
    drill_id: uuid.UUID,
    *,
    result: VerifyResult,
) -> None:
    """Update the drill row with terminal state from ``VerifyResult``."""
    row = session.get(PitrRestoreDrill, drill_id)
    if row is None:
        logger.error("pitr drill row %s vanished before finalize", drill_id)
        return
    if row.status == STATUS_CANCELLED:
        return

    row.finished_at = datetime.now(timezone.utc)
    row.status = STATUS_SUCCESS if result.passed else STATUS_FAILURE
    row.restored_alembic_revision = result.alembic_revision
    row.user_count = result.user_count
    row.project_count = result.project_count
    row.document_count = result.document_count

    if result.passed:
        row.error_text = None
        row.progress_phase = "complete"
        row.progress_message = "Restore drill passed every verification check."
    else:
        lines = []
        if result.error:
            lines.append(f"engine: {result.error}")
        for check in result.checks:
            if not check.passed:
                lines.append(f"{check.name}: {check.detail or 'failed'}")
        text_blob = "\n".join(lines) or "drill failed without recorded checks"
        row.error_text = text_blob[:MAX_ERROR_TEXT]
        row.progress_phase = "failed"
        row.progress_message = row.error_text
    row.progress_updated_at = row.finished_at

    session.add(row)
    session.commit()


def list_drills(session: Session, *, limit: int = 50) -> list[PitrRestoreDrill]:
    """Most-recent-first listing for the DR dashboard."""
    if limit < 1:
        raise ValueError("limit must be >= 1")
    return list(
        session.scalars(
            select(PitrRestoreDrill)
            .order_by(PitrRestoreDrill.started_at.desc())  # type: ignore[attr-defined]
            .limit(limit)
        ).all()
    )
