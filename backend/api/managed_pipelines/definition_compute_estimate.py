"""Estimated monthly compute of a pipeline's schedules, shown beside its switch."""

from __future__ import annotations

import uuid
from dataclasses import asdict

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from backend.api.auth.tenant_capabilities import require_project_confined_tenant_capability
from backend.api.deps import get_session
from backend.api.managed_pipelines.helpers import _load_definition_project
from backend.core.auth.base import AuthUser
from backend.modules.managed_pipelines.schedule_compute_estimate import (
    EstimateStatus,
    estimate_schedule_compute,
)

router = APIRouter()


class PipelineScheduleComputeEstimate(BaseModel):
    """``status`` says why a figure is missing: ``not_run_yet`` (no successful
    run), ``not_measured`` (runs carry no metered compute), ``no_schedule`` (no
    enabled cron or interval trigger) or ``estimated``."""

    status: EstimateStatus
    runs_measured: int
    vcpu_hours_per_run: float | None
    scheduled_runs_per_month: float
    monthly_vcpu_hours: float | None
    usd_per_vcpu_hour: float | None
    monthly_usd: float | None


@router.get(
    "/definitions/{definition_id}/schedule-compute-estimate",
    response_model=PipelineScheduleComputeEstimate,
)
def get_definition_schedule_compute_estimate(
    definition_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> PipelineScheduleComputeEstimate:
    """Monthly vCPU-hours, and USD at the tenant's compute price, of this pipeline's schedules."""

    with get_session() as session:
        _project, definition = _load_definition_project(session, definition_id, user)
        return PipelineScheduleComputeEstimate(
            **asdict(estimate_schedule_compute(session, definition))
        )
