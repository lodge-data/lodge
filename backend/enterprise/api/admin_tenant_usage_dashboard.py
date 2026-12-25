"""Admin per-tenant usage dashboard endpoint.

Reads against the ``usage_events`` stream + ``tenant_quotas``
rows to produce a snapshot of every canonical metric for one
tenant: current value, kind, quota status when configured.

Distinct from:

- ``/admin/tenant-quotas/{id}/status`` — single
  metric, narrow JSON; the dashboard endpoint surfaces every
  metric in one call.
- ``/admin/transforms/usage`` — transform-specific
  cost breakdown.
- ``/admin/usage`` (legacy) — LLM token cost rollups.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from backend.api.auth import require_system_admin
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.enterprise.api._caller_tenant import caller_tenant_id
from backend.enterprise.entitlements import require_enterprise_admin_entitlement
from backend.enterprise.metering.dashboard import (
    MetricSnapshot,
    get_tenant_usage_snapshot,
)
from backend.enterprise.metering.quotas import QuotaStatus
from backend.models.tenants.quotas import QUOTA_PERIODS
from backend.models.tenants.tenants import Tenant
from backend.modules.metering.ai_funding import funding_status
from backend.modules.metering.resources import resource_status

logger = logging.getLogger(__name__)

# Enterprise-plan gate: every route in this router 403s on a
# Business deployment (see backend.enterprise.entitlements).
router = APIRouter(
    prefix="/admin/tenant-usage",
    tags=["admin", "metering"],
    dependencies=[Depends(require_enterprise_admin_entitlement)],
)


class QuotaStatusRead(BaseModel):
    """Wire-shape of :class:`QuotaStatus` (the dataclass holds
    UUID + ints; pydantic lets us serialize cleanly + validate
    on the way back if a future endpoint accepts the same shape)."""

    tenant_id: uuid.UUID
    metric: str
    period: str
    limit: int
    used: int
    exceeded: bool
    remaining: int

    @classmethod
    def from_dataclass(cls, status_obj: QuotaStatus) -> "QuotaStatusRead":
        return cls(
            tenant_id=status_obj.tenant_id,
            metric=status_obj.metric,
            period=status_obj.period,
            limit=status_obj.limit,
            used=status_obj.used,
            exceeded=status_obj.exceeded,
            remaining=status_obj.remaining,
        )


class MetricSnapshotRead(BaseModel):
    metric: str
    kind: str
    period: str
    value: int
    quota: Optional[QuotaStatusRead] = None

    @classmethod
    def from_dataclass(cls, snap: MetricSnapshot) -> "MetricSnapshotRead":
        return cls(
            metric=snap.metric,
            kind=snap.kind,
            period=snap.period,
            value=snap.value,
            quota=(QuotaStatusRead.from_dataclass(snap.quota) if snap.quota is not None else None),
        )


class TenantUsageDashboardRead(BaseModel):
    tenant_id: uuid.UUID
    period: str
    sampled_at: datetime
    metrics: list[MetricSnapshotRead]
    ai_funding: dict[str, Any] | None = None
    resources: list[dict[str, Any]] = Field(default_factory=list)


def _build_dashboard(tenant_id: uuid.UUID, period: str) -> TenantUsageDashboardRead:
    if period not in QUOTA_PERIODS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"unknown period {period!r}; must be one of {sorted(QUOTA_PERIODS)!r}",
        )

    with get_session() as session:
        if session.get(Tenant, tenant_id) is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"tenant {tenant_id} not found",
            )
        snapshot = get_tenant_usage_snapshot(
            session,
            tenant_id=tenant_id,
            period=period,
        )
        return TenantUsageDashboardRead(
            tenant_id=snapshot.tenant_id,
            period=snapshot.period,
            sampled_at=snapshot.sampled_at,
            metrics=[MetricSnapshotRead.from_dataclass(m) for m in snapshot.metrics],
            ai_funding=funding_status(session, tenant_id),
            resources=resource_status(session, tenant_id),
        )


_PERIOD_QUERY = Query(
    default="monthly",
    description=(
        "Window over which COUNTER metrics aggregate. "
        "Gauge metrics ignore this — latest sample wins. "
        f"One of: {sorted(QUOTA_PERIODS)!r}"
    ),
)


@router.get("/self", response_model=TenantUsageDashboardRead)
def get_own_tenant_dashboard(
    period: str = _PERIOD_QUERY,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
) -> TenantUsageDashboardRead:
    """The caller's own tenant usage snapshot. Takes no tenant parameter:
    the tenant is the caller's, so a tenant admin can never read another's."""
    return _build_dashboard(caller_tenant_id(user), period)


@router.get("/{tenant_id}", response_model=TenantUsageDashboardRead)
def get_tenant_dashboard(
    tenant_id: uuid.UUID,
    period: str = _PERIOD_QUERY,
    _user: AuthUser = Depends(require_system_admin),
) -> TenantUsageDashboardRead:
    """Snapshot of every canonical metric for one tenant.

    The response includes a row for every canonical metric — a
    metric with no recorded events returns ``value=0`` and
    ``quota=null``. UIs render the seven-row grid stably across
    reads.

    404 when the tenant does not exist (anti-enumeration: an
    admin-only endpoint can return a precise 404 since the
    caller already passed admin gating).
    """

    return _build_dashboard(tenant_id, period)
