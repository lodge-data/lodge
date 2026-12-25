"""Admin SLO overview endpoint.

``GET /api/admin/slo/overview`` returns the current state of every
registered scheduled task, classified into healthy / stale / failing
/ running / unknown buckets. Plus a summary strip suitable for a
header "dashboard" at a glance.

Derivation is pure (see :mod:`backend.modules.slo.service`); this
endpoint is a thin FastAPI adapter that reads ``ScheduledTaskState``
rows and passes everything down.

Admin-gated to match every other ``/admin/*`` endpoint. The signals
themselves (scheduler health, task failure, running-too-long) are
operational details that an unauthenticated caller shouldn't be
able to use as a liveness probe for attack timing.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select

import backend.core.ops.scheduled_tasks as task_ops
from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.models.operations.scheduled_task_states import ScheduledTaskState
from backend.modules.slo import SloOverview, compute_overview

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/slo", tags=["admin", "slo"])


class SloSummaryOut(BaseModel):
    total: int
    healthy: int
    stale: int
    failing: int
    running: int
    unknown: int


class SloTaskOut(BaseModel):
    task_name: str
    description: str
    cron: str
    enabled: bool
    status: str
    last_run_at: Optional[datetime]
    last_status: Optional[str]
    last_error: Optional[str]
    last_duration_ms: Optional[int]
    next_run_at: Optional[datetime]
    stale_threshold_at: Optional[datetime]


class SloOverviewResponse(BaseModel):
    summary: SloSummaryOut
    tasks: list[SloTaskOut]


def _serialize(overview: SloOverview) -> SloOverviewResponse:
    return SloOverviewResponse(
        summary=SloSummaryOut(
            total=overview.summary.total,
            healthy=overview.summary.healthy,
            stale=overview.summary.stale,
            failing=overview.summary.failing,
            running=overview.summary.running,
            unknown=overview.summary.unknown,
        ),
        tasks=[
            SloTaskOut(
                task_name=t.task_name,
                description=t.description,
                cron=t.cron,
                enabled=t.enabled,
                status=t.status,
                last_run_at=t.last_run_at,
                last_status=t.last_status,
                last_error=t.last_error,
                last_duration_ms=t.last_duration_ms,
                next_run_at=t.next_run_at,
                stale_threshold_at=t.stale_threshold_at,
            )
            for t in overview.tasks
        ],
    )


@router.get("/overview", response_model=SloOverviewResponse)
def slo_overview(
    _admin: AuthUser = Depends(require_system_admin),
) -> SloOverviewResponse:
    """Return per-task SLO status + summary counts.

    Reads the registry (in-memory, no DB) and joins against
    ``ScheduledTaskState`` rows. One batched SELECT covers every
    task — N+1 is impossible because the set of registered tasks
    is fixed + small.
    """
    tasks = task_ops.get_registry()
    now = datetime.now(timezone.utc)
    with get_session() as session:
        rows = session.execute(select(ScheduledTaskState)).scalars().all()
        states = {row.task_name: row for row in rows}
        overview = compute_overview(tasks, states, now)
    return _serialize(overview)


# ---------------------------------------------------------------------------
# Surface dashboards
# ---------------------------------------------------------------------------


class SurfaceSloOut(BaseModel):
    surface: str
    title: str
    objective: str
    measured: str
    status: str
    window: str
    available: bool = True
    detail: Optional[str] = None


class SurfaceDashboardsResponse(BaseModel):
    surfaces: list[SurfaceSloOut]


@router.get("/dashboards", response_model=SurfaceDashboardsResponse)
def slo_dashboards(
    _admin: AuthUser = Depends(require_system_admin),
) -> SurfaceDashboardsResponse:
    """Return per-surface SLO summaries (ingestion, jobs,
    realtime, API throughput, plus instrumentation-pending
    placeholders for API latency and search).

    Read-only: each surface runs one or two SELECTs against
    existing tables. No new instrumentation in this endpoint —
    the goal is to expose what Lodge already knows.
    """
    from backend.modules.slo.dashboards import compute_surface_dashboards

    with get_session() as session:
        surfaces = compute_surface_dashboards(session)
    return SurfaceDashboardsResponse(
        surfaces=[
            SurfaceSloOut(
                surface=s.surface,
                title=s.title,
                objective=s.objective,
                measured=s.measured,
                status=s.status,
                window=s.window,
                available=s.available,
                detail=s.detail,
            )
            for s in surfaces
        ],
    )
