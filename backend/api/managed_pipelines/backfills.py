"""Backfill routes for managed-pipeline admin APIs."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import col, select

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.api.managed_pipelines.contracts import ManagedPipelineBackfillCreateRequest
from backend.api.managed_pipelines.helpers import (
    _backfill_read,
    _backfill_status_from_run,
    _backfill_window_compare_value,
    _load_definition_project,
    _to_http_error,
)
from backend.core.auth.base import AuthUser
from backend.models.pipelines import (
    ManagedPipelineBackfill,
    ManagedPipelineBackfillRead,
    ManagedPipelineBackfillStatus,
)
from backend.modules.managed_pipelines import (
    ManagedPipelineConflictError,
    ManagedPipelineNotFoundError,
    ManagedPipelineValidationError,
    definition_to_parts,
    start_pipeline_run,
)
from backend.workers.managed_pipelines import enqueue_managed_pipeline_advance

router = APIRouter()


@router.get(
    "/definitions/{definition_id}/backfills",
    response_model=list[ManagedPipelineBackfillRead],
)
def list_definition_backfills(
    definition_id: uuid.UUID,
    limit: int = Query(default=25, ge=1, le=100),
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> list[ManagedPipelineBackfillRead]:
    """List operator-requested full-pipeline backfills for a definition."""

    with get_session() as session:
        project, definition = _load_definition_project(session, definition_id, user)
        rows = session.exec(
            select(ManagedPipelineBackfill)
            .where(ManagedPipelineBackfill.definition_id == definition.id)
            .where(ManagedPipelineBackfill.project_id == project.id)
            .where(ManagedPipelineBackfill.tenant_id == project.tenant_id)
            .order_by(col(ManagedPipelineBackfill.created_at).desc())
            .limit(limit)
        ).all()
        return [_backfill_read(session, row) for row in rows]


@router.post(
    "/definitions/{definition_id}/backfills",
    response_model=ManagedPipelineBackfillRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_definition_backfill(
    definition_id: uuid.UUID,
    body: ManagedPipelineBackfillCreateRequest | None = None,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> ManagedPipelineBackfillRead:
    """Request a governed full-pipeline backfill and start its run."""

    actor_id = parse_actor(user)
    body = body or ManagedPipelineBackfillCreateRequest()
    if (
        body.window_start
        and body.window_end
        and _backfill_window_compare_value(body.window_start)
        > _backfill_window_compare_value(body.window_end)
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="window_start must be before window_end",
        )

    with get_session() as session:
        project, definition = _load_definition_project(session, definition_id, user)
        nodes, _triggers = definition_to_parts(session, definition)
        backfill = ManagedPipelineBackfill(
            tenant_id=project.tenant_id,
            definition_id=definition.id,
            project_id=project.id,
            requested_by=actor_id,
            status=ManagedPipelineBackfillStatus.REQUESTED.value,
            reason=body.reason,
            window_start=body.window_start,
            window_end=body.window_end,
            target_node_keys=[],
            input_reset_policy="none",
            blast_radius={
                "mode": "full_pipeline",
                "node_count": len([node for node in nodes if node.enabled]),
                "definition_version": definition.active_version,
            },
        )
        session.add(backfill)
        session.flush()
        input_fingerprints: dict[str, Any] = {
            "backfill_id": str(backfill.id),
            "backfill_mode": "full_pipeline",
        }
        if body.window_start:
            input_fingerprints["window_start"] = body.window_start.isoformat()
        if body.window_end:
            input_fingerprints["window_end"] = body.window_end.isoformat()
        try:
            run = start_pipeline_run(
                session,
                project=project,
                definition_id=definition.id,
                trigger_reason="backfill",
                actor_id=actor_id,
                run_key=f"backfill:{backfill.id}",
                input_fingerprints=input_fingerprints,
                advance_immediately=False,
            )
        except (
            ManagedPipelineConflictError,
            ManagedPipelineValidationError,
            ManagedPipelineNotFoundError,
        ) as exc:
            raise _to_http_error(exc) from exc
        backfill.run_id = run.id
        backfill.status = _backfill_status_from_run(run.status)
        session.add(backfill)
        session.commit()
        session.refresh(backfill)
        enqueue_managed_pipeline_advance(run_id=run.id, actor_id=actor_id, tenant_id=run.tenant_id)
        return _backfill_read(session, backfill)


@router.get("/backfills/{backfill_id}", response_model=ManagedPipelineBackfillRead)
def get_backfill(
    backfill_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> ManagedPipelineBackfillRead:
    """Read one managed-pipeline backfill request."""

    with get_session() as session:
        backfill = session.get(ManagedPipelineBackfill, backfill_id)
        if backfill is None:
            raise HTTPException(status_code=404, detail="pipeline backfill not found")
        _load_definition_project(session, backfill.definition_id, user)
        return _backfill_read(session, backfill)
