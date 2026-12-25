"""Admin asset-health dashboard endpoint.

Consumes rows the asset-health worker writes to ``asset_health``. Returns a
grouped per-(project, kind) summary so the dashboard can render a
grid of status tiles without doing client-side joins.

Distinct from ``admin_health`` which covers infrastructure/system
health (DB connectivity, uptime) — that page answers "is the
service alive?", this one answers "is the data in a known state?".

Summary and exceptions are tenant-scoped (``tenant.asset.manage``); the
compute-run controls are deployment-wide and stay system-admin only.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel

from backend.api.auth import is_system_admin_request, require_system_admin
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import caller_tenant_scope, get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.models.operations.health_compute_runs import HealthComputeRunRead
from backend.modules.health.compute_runs import (
    cancel_health_compute_run,
    create_health_compute_run,
    latest_health_compute_run,
)
from backend.modules.health.tenant_report import (
    list_tenant_health_exceptions,
    summarize_tenant_health,
)

router = APIRouter(prefix="/admin", tags=["admin", "health"])


class AssetHealthSummaryRow(BaseModel):
    project_id: uuid.UUID
    project_name: Optional[str]
    kind: str
    total: int
    empty: int
    isolated: int
    source: int
    terminal: int
    intermediate: int
    unknown: int


class AssetHealthSummaryResponse(BaseModel):
    rows: list[AssetHealthSummaryRow]


class AssetHealthExceptionAssetRow(BaseModel):
    project_id: uuid.UUID
    project_name: Optional[str]
    kind: str
    asset_id: uuid.UUID
    asset_name: Optional[str]
    status: str
    computed_at: Optional[datetime]
    updated_at: datetime
    detail_url: str


class AssetHealthExceptionAssetsResponse(BaseModel):
    rows: list[AssetHealthExceptionAssetRow]


class AssetHealthRunResponse(BaseModel):
    run: HealthComputeRunRead | None


def _health_compute_run_read(run: object) -> HealthComputeRunRead:
    return HealthComputeRunRead.model_validate(run)


@router.get(
    "/asset-health",
    response_model=AssetHealthSummaryResponse,
    status_code=status.HTTP_200_OK,
)
def get_asset_health_summary(
    admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> AssetHealthSummaryResponse:
    """Grouped lineage-status breakdown by project + kind.

    A system admin sees the cross-tenant operational view, opted into
    explicitly rather than through ``tenant_id=None`` semantics. Every other
    caller sees exactly their own tenant's assets (never deployment-level
    NULL-tenant assets), and nothing when no tenant resolves.
    """
    if not is_system_admin_request(admin) and caller_tenant_scope(admin) is None:
        return AssetHealthSummaryResponse(rows=[])
    with get_session() as session:
        rows = summarize_tenant_health(session)
        return AssetHealthSummaryResponse(
            rows=[AssetHealthSummaryRow(**r) for r in rows],
        )


@router.get(
    "/asset-health/exceptions",
    response_model=AssetHealthExceptionAssetsResponse,
    status_code=status.HTTP_200_OK,
)
def get_asset_health_exceptions(
    admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> AssetHealthExceptionAssetsResponse:
    """Concrete assets behind the health summary's exception counts.

    Scoped exactly like the summary: all tenants for a system admin, the
    caller's own tenant alone for everyone else.
    """
    if not is_system_admin_request(admin) and caller_tenant_scope(admin) is None:
        return AssetHealthExceptionAssetsResponse(rows=[])
    with get_session() as session:
        rows = list_tenant_health_exceptions(session)
        return AssetHealthExceptionAssetsResponse(
            rows=[AssetHealthExceptionAssetRow(**r) for r in rows],
        )


@router.get(
    "/asset-health/compute-runs/latest",
    response_model=AssetHealthRunResponse,
    status_code=status.HTTP_200_OK,
)
def get_latest_asset_health_compute_run(
    _admin: AuthUser = Depends(require_system_admin),
) -> AssetHealthRunResponse:
    """Return the latest durable health-compute run, if any."""
    with get_session() as session:
        run = latest_health_compute_run(session)
        return AssetHealthRunResponse(
            run=_health_compute_run_read(run) if run is not None else None
        )


@router.post(
    "/asset-health/compute-runs",
    response_model=HealthComputeRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def queue_asset_health_compute_run(
    admin: AuthUser = Depends(require_system_admin),
) -> HealthComputeRunRead:
    """Queue a full worker-backed health compute run."""
    actor_id = parse_actor(admin)
    with get_session() as session:
        run = create_health_compute_run(
            session,
            requested_by=actor_id,
            source="manual",
        )

    from backend.workers.schedules.tasks import plan_health_compute_run

    plan_health_compute_run.send(str(run.id))
    return _health_compute_run_read(run)


@router.post(
    "/asset-health/compute-runs/{run_id}/cancel",
    response_model=HealthComputeRunRead,
    status_code=status.HTTP_200_OK,
)
def cancel_asset_health_compute_run(
    run_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> HealthComputeRunRead:
    """Cancel a queued/planning/running health-compute run."""
    with get_session() as session:
        return _health_compute_run_read(cancel_health_compute_run(session, run_id))
