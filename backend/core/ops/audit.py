"""
Audit trail for pipeline decisions.

Records every create/merge/skip/fail decision with reasoning,
confidence, and source information. Queryable for compliance.
"""

import logging
import uuid
from datetime import datetime, timezone

from sqlmodel import Session, col, select, text

from backend.models.pipelines.pipeline_runs import PipelineAuditEntry

logger = logging.getLogger(__name__)


def log_decision(
    session: Session,
    run_id: uuid.UUID,
    item_id: str,
    action: str,
    details: dict | None = None,
    reasoning: str = "",
) -> PipelineAuditEntry:
    """Record a pipeline decision in the audit trail."""
    entry = PipelineAuditEntry(
        run_id=run_id,
        item_id=item_id,
        action=action,
        details=details or {},
        reasoning=reasoning[:2000],
        timestamp=datetime.now(timezone.utc),
    )
    session.add(entry)
    return entry


def get_audit_entries(
    session: Session,
    run_id: uuid.UUID,
    action: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[PipelineAuditEntry]:
    """Query audit entries for a pipeline run."""
    query = select(PipelineAuditEntry).where(PipelineAuditEntry.run_id == run_id)
    if action:
        query = query.where(PipelineAuditEntry.action == action)
    query = query.order_by(col(PipelineAuditEntry.timestamp).desc()).limit(limit).offset(offset)
    return list(session.exec(query).all())


def get_audit_summary(
    session: Session,
    run_id: uuid.UUID,
) -> dict:
    """Summary of audit entries by action type."""
    result = session.exec(
        text(
            "SELECT action, count(*) as count "
            "FROM pipeline_audit WHERE run_id = :run_id "
            "GROUP BY action ORDER BY count DESC"
        ),
        params={"run_id": str(run_id)},
    ).all()
    return {row[0]: row[1] for row in result}
