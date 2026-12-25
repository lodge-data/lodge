"""Job cancellation and resume routes."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.jobs.access import require_job_viewer
from backend.api.jobs.runtime import TERMINAL_STATUSES
from backend.core.auth.base import AuthUser
from backend.core.jobs.cancel_flag import clear_cancel_flag, set_cancel_flag
from backend.models.connectors.ingestion_jobs import IngestionJob

router = APIRouter(prefix="/jobs", tags=["jobs"])
logger = logging.getLogger(__name__)


def _job_is_waiting_for_transient_retry(job: IngestionJob) -> bool:
    details = job.result_details or {}
    return isinstance(details, dict) and details.get("phase") == "retrying_transient_failure"


@router.post("/{job_id}/cancel", status_code=status.HTTP_202_ACCEPTED)
def cancel_job(
    job_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Request cancellation of a running job."""
    with get_session() as session:
        job = session.get(IngestionJob, job_id, with_for_update=True)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        require_job_viewer(job, user)
        verify_project_access(session, job.project_id, user, capability="asset.read.content")
        verify_project_capability(session, job.project_id, user, "asset.write.content")
        if job.status in TERMINAL_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot cancel job in status '{job.status}'",
            )
        if job.job_type == "file_promotion":
            job.status = "cancelled"
            job.completed_at = datetime.now(timezone.utc)
            job.result_details = {
                **(job.result_details or {}),
                "cancel_requested": True,
                "phase_label": "Document processing cancelled",
            }
            session.add(job)
            session.commit()
            return {"job_id": str(job.id), "cancel_requested": True, "status": "cancelled"}
        if (
            job.job_type == "connector_sync"
            and job.status == "running"
            and job.connector_id is not None
            and _job_is_waiting_for_transient_retry(job)
        ):
            from backend.core.connectors.jobs.dispatch import release_dispatch_lock
            from backend.modules.managed_pipelines.dispatch.connector_events import (
                release_job_events,
            )

            job.status = "cancelled"
            job.completed_at = datetime.now(timezone.utc)
            job.error_message = job.error_message or "cancelled before connector retry started"
            session.add(job)
            release_job_events(session, job)
            session.commit()
            release_dispatch_lock(job.connector_id, owner_job_id=job.id)
            clear_cancel_flag(job.id)
            logger.info(
                "Cancelled retry-waiting connector sync job %s by user %s",
                job_id,
                user.user_id,
            )
            return {
                "job_id": str(job_id),
                "cancel_requested": True,
                "status": "cancelled",
            }

    set_cancel_flag(job_id)
    logger.info("Cancel requested for job %s by user %s", job_id, user.user_id)
    return {"job_id": str(job_id), "cancel_requested": True}


@router.post("/{job_id}/resume", status_code=status.HTTP_202_ACCEPTED)
def resume_job(
    job_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Run a finished or broker-dead-lettered connector sync again through its pipeline.

    A connection never syncs on its own, so the sync is resumed by starting a
    manual run of the pipeline it ran in, from the same step onward. The new
    run starts the new sync job; poll the returned pipeline run for it.
    """
    from backend.api.auth.tenant_capabilities import has_tenant_capability
    from backend.api.managed_pipelines.helpers import _load_definition_project
    from backend.core.connectors.jobs.dispatch import (
        connector_sync_dispatch_is_dead_lettered,
        release_dispatch_lock,
    )
    from backend.models.connectors.configs import ConnectorConfig
    from backend.modules.managed_pipelines.connector_pipelines.reruns import (
        job_pipeline_step,
        rerun_pipeline_step,
    )
    from backend.modules.managed_pipelines.dispatch.connector_events import release_job_events
    from backend.modules.managed_pipelines.errors import (
        ManagedPipelineConflictError,
        ManagedPipelineNotFoundError,
        ManagedPipelineValidationError,
    )

    with get_session() as session:
        job = session.get(IngestionJob, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        require_job_viewer(job, user)
        verify_project_access(session, job.project_id, user, capability="asset.read.content")
        verify_project_capability(session, job.project_id, user, "asset.write.content")
        if job.job_type != "connector_sync" or job.connector_id is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Only connector_sync jobs can be resumed; this job is type '{job.job_type}'"
                ),
            )
        dead_lettered_pending_dispatch = (
            job.status == "pending"
            and connector_sync_dispatch_is_dead_lettered(job.id, job.connector_id)
        )
        if job.status not in TERMINAL_STATUSES and not dead_lettered_pending_dispatch:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot resume job in status '{job.status}' -- already active",
            )

        connector = session.get(ConnectorConfig, job.connector_id)
        if connector is None:
            raise HTTPException(
                status_code=404,
                detail="Connector for this job no longer exists",
            )
        if connector.status == "disconnected":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Connector is disconnected; reconnect before resuming",
            )
        try:
            step = job_pipeline_step(session, job)
        except ManagedPipelineConflictError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        project, _definition = _load_definition_project(session, step.definition_id, user)
        if not has_tenant_capability(user, "tenant.pipeline.manage", tenant_id=project.tenant_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Running this pipeline needs permission to manage pipelines.",
            )

        verify_project_irb_active(
            session,
            job.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            job.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        if dead_lettered_pending_dispatch:
            now = datetime.now(timezone.utc)
            details = dict(job.result_details or {})
            details["dispatch_recovery"] = "dead_lettered_before_start"
            job.status = "failed"
            job.completed_at = now
            job.error_message = (
                "Connector sync dispatch was dead-lettered before the worker started; "
                "an operator resumed it through its pipeline."
            )
            job.result_details = details
            session.add(job)
            session.commit()
            release_dispatch_lock(connector.id, owner_job_id=job.id)

        # Whatever events the old sync never processed go back to the inbox
        # for the next listening run; the rerun syncs the connection itself.
        release_job_events(session, job)
        try:
            run = rerun_pipeline_step(
                session,
                project=project,
                step=step,
                actor_id=parse_actor(user),
                run_key=f"resume-job:{job.id}:{uuid.uuid4()}",
            )
        except (
            ManagedPipelineConflictError,
            ManagedPipelineNotFoundError,
            ManagedPipelineValidationError,
        ) as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        session.commit()
        run_id = run.id

    clear_cancel_flag(job_id)
    logger.info(
        "Resumed job %s through pipeline %s step %s -> run %s by user %s",
        job_id,
        step.definition_id,
        step.node_key,
        run_id,
        user.user_id,
    )
    return {
        "pipeline_run_id": str(run_id),
        "pipeline_definition_id": str(step.definition_id),
        "pipeline_node_key": step.node_key,
        "previous_job_id": str(job_id),
        "status": "pending",
    }
