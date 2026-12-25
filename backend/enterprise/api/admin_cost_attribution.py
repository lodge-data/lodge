"""Per-project cost attribution endpoint.

Surfaces a tenant's metering rollup broken down by project. Lets
operators identify the heavy projects driving the bill, or wire
internal chargeback flows.

Sibling endpoints:
- ``/admin/tenant-usage/{id}`` — tenant-wide snapshot
- ``/admin/billing-reports`` — cross-tenant aggregate
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from backend.api.auth import require_system_admin
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.enterprise.api._caller_tenant import caller_tenant_id
from backend.enterprise.entitlements import require_enterprise_admin_entitlement
from backend.enterprise.metering.cost_attribution import (
    ProjectCostRow,
    generate_project_cost_attribution,
)
from backend.models.tenants.tenants import Tenant

logger = logging.getLogger(__name__)

# Enterprise-plan gate: every route in this router 403s on a
# Business deployment (see backend.enterprise.entitlements).
router = APIRouter(
    prefix="/admin/cost-attribution",
    tags=["admin", "metering"],
    dependencies=[Depends(require_enterprise_admin_entitlement)],
)


class ProjectCostRowRead(BaseModel):
    project_id: uuid.UUID
    project_name: str
    metric: str
    kind: str
    value: int

    @classmethod
    def from_dataclass(cls, r: ProjectCostRow) -> "ProjectCostRowRead":
        return cls(
            project_id=r.project_id,
            project_name=r.project_name,
            metric=r.metric,
            kind=r.kind,
            value=r.value,
        )


class CostAttributionRead(BaseModel):
    tenant_id: uuid.UUID
    period_start: datetime
    period_end: datetime
    row_count: int
    rows: list[ProjectCostRowRead]


def _build_attribution(
    tenant_id: uuid.UUID, since: Optional[datetime], until: Optional[datetime]
) -> CostAttributionRead:
    if since is not None and until is not None and until <= since:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="'until' must be strictly after 'since'",
        )

    with get_session() as session:
        if session.get(Tenant, tenant_id) is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"tenant {tenant_id} not found",
            )
        report = generate_project_cost_attribution(
            session,
            tenant_id=tenant_id,
            since=since,
            until=until,
        )
        return CostAttributionRead(
            tenant_id=report.tenant_id,
            period_start=report.period_start,
            period_end=report.period_end,
            row_count=len(report.rows),
            rows=[ProjectCostRowRead.from_dataclass(r) for r in report.rows],
        )


_SINCE_QUERY = Query(
    default=None,
    description=(
        "Window start (inclusive). Defaults to start of "
        "current UTC month. Naive timestamps coerce to UTC."
    ),
)
_UNTIL_QUERY = Query(
    default=None,
    description="Window end (exclusive). Defaults to now. Naive timestamps coerce to UTC.",
)


@router.get("/self", response_model=CostAttributionRead)
def get_own_cost_attribution(
    since: Optional[datetime] = _SINCE_QUERY,
    until: Optional[datetime] = _UNTIL_QUERY,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
) -> CostAttributionRead:
    """Per-project cost breakdown for the caller's own tenant. Takes no tenant
    parameter; 400 when the session has no tenant."""
    return _build_attribution(caller_tenant_id(user), since, until)


@router.get("/{tenant_id}", response_model=CostAttributionRead)
def get_cost_attribution(
    tenant_id: uuid.UUID,
    since: Optional[datetime] = _SINCE_QUERY,
    until: Optional[datetime] = _UNTIL_QUERY,
    _user: AuthUser = Depends(require_system_admin),
) -> CostAttributionRead:
    """Per-project cost breakdown for one tenant.

    Counter metrics aggregate via SUM grouped by project; gauge
    metrics report the latest sample within the window per
    project. Projects without events in the window are excluded
    (consumption-shape, not enumeration-shape — the per-tenant
    usage dashboard handles the every-metric grid).

    404 when the tenant doesn't exist. 422 on inverted window.
    """
    return _build_attribution(tenant_id, since, until)
