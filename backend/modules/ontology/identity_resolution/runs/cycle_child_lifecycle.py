"""Fenced terminal lifecycle for inline resolution-cycle pass runs."""

from __future__ import annotations

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_CANCELLING,
    RESOLUTION_RUN_FAILED,
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_RUNNING,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.runs.run_events import (
    publish_resolution_run_terminal_event,
)

_ACTIVE_RUN_STATUSES = (
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_RUNNING,
    RESOLUTION_RUN_CANCELLING,
)


def terminalize_active_cycle_children(
    session: Session,
    *,
    root_run: EntityResolutionRun,
    status: str,
    error_text: str | None,
    execution_state: str | None = None,
    recovery_reason: str | None = None,
) -> int:
    """Lock and terminalize active inline children in the root's exact scope."""

    cycle = dict((root_run.metadata_json or {}).get("resolution_cycle") or {})
    if cycle.get("cycle_run_id") is not None:
        return 0
    statement = (
        select(EntityResolutionRun)
        .where(col(EntityResolutionRun.project_id) == root_run.project_id)
        .where(col(EntityResolutionRun.contract_id) == root_run.contract_id)
        .where(col(EntityResolutionRun.status).in_(_ACTIVE_RUN_STATUSES))
        .where(
            func.jsonb_extract_path_text(
                EntityResolutionRun.metadata_json,
                "resolution_cycle",
                "cycle_run_id",
            )
            == str(root_run.id)
        )
        .with_for_update()
    )
    if root_run.tenant_id is None:
        statement = statement.where(col(EntityResolutionRun.tenant_id).is_(None))
    else:
        statement = statement.where(col(EntityResolutionRun.tenant_id) == root_run.tenant_id)
    statement = statement.where(owned_by_clause(EntityResolutionRun, root_run.project_branch_id))

    children = session.exec(statement).all()
    completed_at = root_run.completed_at or utcnow()
    for child in children:
        detail = {"cycle_root_id": str(root_run.id)}
        if execution_state is not None:
            detail["execution_state"] = execution_state
        if recovery_reason is not None:
            detail["recovery_reason"] = recovery_reason
        child.status = status
        child.completed_at = completed_at
        child.updated_at = completed_at
        child.error_text = error_text
        child.progress = {
            "stage": status,
            "detail": detail,
            "updated_at": completed_at.isoformat(),
        }
        session.add(child)
        publish_resolution_run_terminal_event(session, run=child)
    return len(children)


def interrupt_active_cycle_children(
    session: Session,
    *,
    root_run: EntityResolutionRun,
    reason: str,
) -> int:
    """Record abandoned pass attempts after the root execution is fenced."""

    return terminalize_active_cycle_children(
        session,
        root_run=root_run,
        status=RESOLUTION_RUN_FAILED,
        error_text=(
            "Resolution cycle pass was interrupted after its root worker lost ownership; "
            "a replacement pass may resume from the root's durable checkpoints."
        ),
        execution_state="interrupted",
        recovery_reason=reason,
    )


__all__ = ["interrupt_active_cycle_children", "terminalize_active_cycle_children"]
