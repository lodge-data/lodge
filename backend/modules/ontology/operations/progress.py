"""Shared progress persistence for worker-backed ontology operations."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.operation_progress import OperationProgress


def record_operation_progress(
    session: Session,
    *,
    run: OntologyOperationRun,
    operation_kind: str,
    counts: dict[str, Any] | None = None,
    stage: str | None = None,
    detail: str | None = None,
    status: str | None = None,
) -> OperationProgress:
    row = session.exec(
        select(OperationProgress)
        .where(col(OperationProgress.operation_kind) == operation_kind)
        .where(col(OperationProgress.operation_id) == run.id)
    ).first()
    if row is None:
        row = OperationProgress(
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            operation_kind=operation_kind,
            operation_id=run.id,
            project_branch_id=run.project_branch_id,
        )
        session.add(row)
    if stage is not None:
        row.stage = stage[:128]
        row.stages_completed += 1
    if detail is not None:
        row.detail = detail[:512]
    if status is not None:
        row.status = status
        row.completed_at = utcnow() if status in {"completed", "failed", "cancelled"} else None
    if counts:
        summary = ", ".join(f"{key}={value}" for key, value in sorted(counts.items()))
        if summary:
            row.detail = summary[:512]
    session.add(row)
    return row


__all__ = ["record_operation_progress"]
