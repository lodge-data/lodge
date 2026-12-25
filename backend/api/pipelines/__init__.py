"""Pipeline monitoring API: list runs, get metrics, view audit trail, cancel/delete."""

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import col, delete, select

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.models.pipelines.pipeline_runs import PipelineAuditEntry, PipelineRun, PipelineRunRead

router = APIRouter(prefix="/pipelines", tags=["pipelines"])
logger = logging.getLogger(__name__)


@router.get("", response_model=list[PipelineRunRead])
def list_runs(
    project_id: uuid.UUID = Query(...),
    status: Optional[str] = Query(default=None),
    pipeline_type: Optional[str] = Query(default=None),
    limit: int = Query(default=50, le=200),
    user: AuthUser = Depends(get_current_user),
) -> list[PipelineRunRead]:
    """List pipeline runs for a project, optionally filtered by status/type."""
    from backend.core.ops.checkpoint import reap_zombie_runs

    with get_session() as session:
        verify_project_access(session, project_id, user, capability="pipeline.read")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        # Sweep zombie runs (workers that died between checkpoints) before
        # returning the list, so the UI never shows stale "running" rows.
        try:
            reap_zombie_runs(session)
        except Exception:
            logger.exception("Zombie reaper failed")

        query = select(PipelineRun).where(PipelineRun.project_id == project_id)
        if status:
            query = query.where(PipelineRun.status == status)
        if pipeline_type:
            query = query.where(PipelineRun.pipeline_type == pipeline_type)
        query = query.order_by(col(PipelineRun.created_at).desc()).limit(limit)
        runs = session.exec(query).all()
        return [PipelineRunRead.model_validate(r) for r in runs]


@router.get("/{run_id}", response_model=PipelineRunRead)
def get_run(
    run_id: uuid.UUID,
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> PipelineRunRead:
    """Get a single pipeline run with full metrics."""
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="pipeline.read")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        run = session.get(PipelineRun, run_id)
        if run is None or run.project_id != project_id:
            raise HTTPException(status_code=404, detail="Pipeline run not found")
        return PipelineRunRead.model_validate(run)


@router.get("/{run_id}/audit")
def get_audit(
    run_id: uuid.UUID,
    project_id: uuid.UUID = Query(...),
    action: Optional[str] = Query(default=None),
    limit: int = Query(default=100, le=500),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Get audit entries for a pipeline run."""
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="pipeline.read")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        run = session.get(PipelineRun, run_id)
        if run is None or run.project_id != project_id:
            raise HTTPException(status_code=404, detail="Pipeline run not found")

        query = select(PipelineAuditEntry).where(PipelineAuditEntry.run_id == run_id)
        if action:
            query = query.where(PipelineAuditEntry.action == action)
        query = query.order_by(col(PipelineAuditEntry.timestamp).desc()).limit(limit)

        entries = session.exec(query).all()
        return {
            "total": len(entries),
            "entries": [
                {
                    "id": str(e.id),
                    "item_id": e.item_id,
                    "action": e.action,
                    "details": e.details,
                    "reasoning": e.reasoning,
                    "timestamp": e.timestamp.isoformat(),
                }
                for e in entries
            ],
        }


@router.post("/{run_id}/cancel")
def cancel_run(
    run_id: uuid.UUID,
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Cancel a running pipeline immediately.

    Marks the run ``cancelled`` in the DB so the UI reflects the user's
    intent on the next poll, and sets a Redis cancel flag so any live
    worker exits cleanly at its next checkpoint boundary. ``complete_run``
    is guarded against overwriting the cancelled status, so if the worker
    happens to finish its current batch between these two steps the cancel
    still sticks.

    Redis flag failures are logged but do not block the DB transition --
    an operator cancelling a run whose worker is already dead must still
    succeed, and the flag is only an optimisation for live workers.
    """
    from backend.core.clients.redis import get_redis

    with get_session() as session:
        verify_project_access(session, project_id, user, capability="pipeline.read")
        verify_project_capability(session, project_id, user, "asset.write.content")
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_MATERIALIZE,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_MATERIALIZE,
        )
        run = session.get(PipelineRun, run_id)
        if run is None or run.project_id != project_id:
            raise HTTPException(status_code=404, detail="Pipeline run not found")
        if run.status != "running":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot cancel run in status '{run.status}'",
            )

        try:
            get_redis().setex(f"lodge:cancel:{run_id}", 86400, "1")
        except Exception:
            logger.exception("Failed to set cancel flag for %s", run_id)

        errors = list(run.error_log or [])
        errors.append(
            {
                "item": "_user_cancel",
                "error": "Cancelled by user",
                "at": datetime.now(timezone.utc).isoformat(),
            }
        )
        run.error_log = errors[-1000:]
        run.status = "cancelled"
        run.completed_at = datetime.now(timezone.utc)
        session.add(run)
        session.commit()

    return {"status": "cancelled", "run_id": str(run_id)}


@router.delete("/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_run(
    run_id: uuid.UUID,
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Delete a pipeline run and its audit entries.

    Rejects if the run is currently running.
    """
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="pipeline.read")
        verify_project_capability(session, project_id, user, "asset.write.content")
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        run = session.get(PipelineRun, run_id)
        if run is None or run.project_id != project_id:
            raise HTTPException(status_code=404, detail="Pipeline run not found")
        if run.status == "running":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot delete a running pipeline. Cancel it first.",
            )

        session.exec(delete(PipelineAuditEntry).where(PipelineAuditEntry.run_id == run_id))
        session.delete(run)
        session.commit()


@router.post("/cleanup")
def cleanup_runs(
    project_id: uuid.UUID = Query(...),
    days: int = Query(default=7, ge=1, le=365),
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> dict:
    """Delete completed pipeline runs older than N days for a project."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    with get_session() as session:
        verify_project_access(session, project_id, user, capability="pipeline.read")
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )

        old_runs = session.exec(
            select(PipelineRun).where(
                PipelineRun.project_id == project_id,
                PipelineRun.status.in_(  # type: ignore[attr-defined]
                    ["complete", "failed", "partial", "cancelled"]
                ),
                PipelineRun.created_at < cutoff,
            )
        ).all()

        deleted = 0
        for run in old_runs:
            session.exec(delete(PipelineAuditEntry).where(PipelineAuditEntry.run_id == run.id))
            session.delete(run)
            deleted += 1
        session.commit()

        return {"deleted": deleted, "cutoff": cutoff.isoformat()}
