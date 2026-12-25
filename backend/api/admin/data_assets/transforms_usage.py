"""Admin transform-usage endpoints.

Cost-attribution rollup across a project's transforms — admin
view for operators answering "what's expensive in this project
this month?". Reads the per-run :class:`TransformUsageEvent`
stream emitted by the executors.

Distinct from :mod:`backend.api.admin.operations.usage` which covers LLM
token cost. The two surfaces share the "admin observability"
slot but track different cost dimensions; keeping them in
separate routers means the wire shapes can evolve
independently.

Endpoint:

- ``GET /api/admin/transforms/usage?project_id=&since_days=N``
  — admin-only. Returns project-scoped totals + per-transform
  breakdown sorted by total_duration_ms desc. Window capped
  at 365 days to bound the aggregation cost on long-history
  projects.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.modules.transforms.metering import summarize_project_usage

router = APIRouter(prefix="/admin/transforms", tags=["admin", "transforms", "usage"])


class TransformUsageRow(BaseModel):
    transform_id: uuid.UUID
    runs: int
    total_duration_ms: int
    total_output_rows: int
    last_run_at: Optional[datetime]


class ProjectTransformUsageResponse(BaseModel):
    project_id: uuid.UUID
    since: datetime
    since_days: int
    total_runs: int
    success_runs: int
    error_runs: int
    total_duration_ms: int
    total_output_rows: int
    per_transform: list[TransformUsageRow]


@router.get("/usage", response_model=ProjectTransformUsageResponse)
def get_project_transform_usage(
    project_id: uuid.UUID = Query(...),
    since_days: int = Query(default=30, ge=1, le=365),
    _admin: AuthUser = Depends(require_system_admin),
) -> ProjectTransformUsageResponse:
    """Project-scoped transform-usage rollup + per-transform
    breakdown. Admin-only.

    Window capped at 365 days. Past that, aggregation is slow
    enough on a busy project that a materialized rollup table
    would be wanted, which is not yet implemented.
    """
    with get_session() as session:
        # 404 on a non-existent project so the endpoint can't
        # double as a project-existence oracle for admin
        # callers (well-formed UUID otherwise returns
        # 200/zero — boolean enumeration via admin token).
        if session.get(Project, project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        since = utcnow() - timedelta(days=since_days)
        summary = summarize_project_usage(session, project_id, since)
        return ProjectTransformUsageResponse(
            project_id=project_id,
            since=since,
            since_days=since_days,
            total_runs=summary.total_runs,
            success_runs=summary.success_runs,
            error_runs=summary.error_runs,
            total_duration_ms=summary.total_duration_ms,
            total_output_rows=summary.total_output_rows,
            per_transform=[
                TransformUsageRow(
                    transform_id=row["transform_id"],
                    runs=row["runs"],
                    total_duration_ms=row["total_duration_ms"],
                    total_output_rows=row["total_output_rows"],
                    last_run_at=row["last_run_at"],
                )
                for row in summary.per_transform
            ],
        )


__all__ = ["router"]
