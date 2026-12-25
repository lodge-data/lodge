"""Admin CRUD for per-tenant per-metric quotas.

Operators set caps via these endpoints; the service-layer
``check_quota_status`` and ``assert_quota`` helpers read the
rows. Call-site gating (transform dispatch, LLM pre-check, API
middleware) opts each domain into enforcement separately.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from backend.api.auth import require_system_admin
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.enterprise.api._caller_tenant import caller_tenant_id
from backend.enterprise.entitlements import require_enterprise_admin_entitlement
from backend.enterprise.metering.quotas import UnknownPeriodError, check_quota_status
from backend.models.tenants.quotas import QUOTA_PERIODS, TenantQuota
from backend.models.tenants.tenants import Tenant
from backend.modules.metering import CANONICAL_METRICS

logger = logging.getLogger(__name__)

# Enterprise-plan gate: every route in this router 403s on a
# Business deployment (see backend.enterprise.entitlements).
router = APIRouter(
    prefix="/admin/tenant-quotas",
    tags=["admin", "metering"],
    dependencies=[Depends(require_enterprise_admin_entitlement)],
)


class TenantQuotaCreate(BaseModel):
    tenant_id: uuid.UUID
    metric: str = Field(max_length=64)
    limit_value: int = Field(gt=0)
    period: str = Field(max_length=32)
    enabled: bool = True


class TenantQuotaUpdate(BaseModel):
    """Partial update. ``None`` = "don't touch". ``metric``,
    ``period``, and ``tenant_id`` are scope-immutable: rotating
    them requires DELETE + POST."""

    limit_value: Optional[int] = Field(default=None, gt=0)
    enabled: Optional[bool] = None


class TenantQuotaRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    metric: str
    limit_value: int
    period: str
    enabled: bool
    created_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime


class TenantQuotaStatusRead(BaseModel):
    """Live status for a configured quota: configured cap +
    current usage + exceeded flag. Reads against the
    usage_events stream every call — operators / dashboards
    can re-poll for fresh numbers."""

    quota: TenantQuotaRead
    used: int
    exceeded: bool
    remaining: int


def _to_read(row: TenantQuota) -> TenantQuotaRead:
    return TenantQuotaRead(
        id=row.id,
        tenant_id=row.tenant_id,
        metric=row.metric,
        limit_value=row.limit_value,
        period=row.period,
        enabled=row.enabled,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _validate_metric_period(metric: str, period: str) -> None:
    if metric not in CANONICAL_METRICS:
        raise HTTPException(
            status_code=422,
            detail=f"unknown metric {metric!r}; must be one of {sorted(CANONICAL_METRICS)!r}",
        )
    if period not in QUOTA_PERIODS:
        raise HTTPException(
            status_code=422,
            detail=f"unknown period {period!r}; must be one of {sorted(QUOTA_PERIODS)!r}",
        )


def _to_status_read(session, row: TenantQuota) -> TenantQuotaStatusRead:
    try:
        stat = check_quota_status(
            session,
            tenant_id=row.tenant_id,
            metric=row.metric,
            period=row.period,
        )
    except UnknownPeriodError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if stat is None:
        return TenantQuotaStatusRead(
            quota=_to_read(row),
            used=0,
            exceeded=False,
            remaining=row.limit_value,
        )
    return TenantQuotaStatusRead(
        quota=_to_read(row),
        used=stat.used,
        exceeded=stat.exceeded,
        remaining=stat.remaining,
    )


@router.get("", response_model=list[TenantQuotaStatusRead])
def list_(
    tenant_id: Optional[uuid.UUID] = Query(default=None),
    _user: AuthUser = Depends(require_system_admin),
) -> list[TenantQuotaStatusRead]:
    with get_session() as session:
        stmt = select(TenantQuota)
        if tenant_id is not None:
            stmt = stmt.where(col(TenantQuota.tenant_id) == tenant_id)
        rows = list(
            session.scalars(
                stmt.order_by(
                    col(TenantQuota.tenant_id),
                    col(TenantQuota.metric),
                )
            )
        )
        return [_to_status_read(session, r) for r in rows]


@router.get("/self", response_model=list[TenantQuotaStatusRead])
def list_own(
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
) -> list[TenantQuotaStatusRead]:
    """Read-only quota status for the caller's own tenant. Takes no tenant
    parameter. Writes stay on the system-admin routes; ``created_by`` (the
    operator who set the cap) is withheld."""
    own_tenant_id = caller_tenant_id(user)
    with get_session() as session:
        rows = list(
            session.scalars(
                select(TenantQuota)
                .where(col(TenantQuota.tenant_id) == own_tenant_id)
                .order_by(col(TenantQuota.metric))
            )
        )
        statuses = [_to_status_read(session, r) for r in rows]
    for item in statuses:
        item.quota.created_by = None
    return statuses


@router.post("", response_model=TenantQuotaRead, status_code=status.HTTP_201_CREATED)
def create(
    body: TenantQuotaCreate,
    user: AuthUser = Depends(require_system_admin),
) -> TenantQuotaRead:
    _validate_metric_period(body.metric, body.period)
    actor_id = parse_actor(user)
    with get_session() as session:
        # Pre-validate tenant existence so an FK violation doesn't
        # surface as a misleading 409 "already exists". The unique
        # constraint on (tenant, metric, period) is then the only
        # remaining IntegrityError shape, so the catch below maps
        # cleanly to 409.
        if session.get(Tenant, body.tenant_id) is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"tenant {body.tenant_id} not found",
            )

        row = TenantQuota(
            tenant_id=body.tenant_id,
            metric=body.metric,
            limit_value=body.limit_value,
            period=body.period,
            enabled=body.enabled,
            created_by=actor_id,
        )
        session.add(row)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            # The (tenant_id, metric, period) unique constraint
            # is now the only IntegrityError shape that can fire
            # — tenant FK is pre-validated above; metric/period/
            # limit are validated at the pydantic layer.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"quota already exists for tenant {body.tenant_id} "
                    f"metric {body.metric} period {body.period}"
                ),
            ) from None
        session.refresh(row)
        return _to_read(row)


@router.get("/{quota_id}", response_model=TenantQuotaRead)
def get_one(
    quota_id: uuid.UUID,
    _user: AuthUser = Depends(require_system_admin),
) -> TenantQuotaRead:
    with get_session() as session:
        row = session.get(TenantQuota, quota_id)
        if row is None:
            raise HTTPException(status_code=404, detail="quota not found")
        return _to_read(row)


@router.patch("/{quota_id}", response_model=TenantQuotaRead)
def update(
    quota_id: uuid.UUID,
    body: TenantQuotaUpdate,
    _user: AuthUser = Depends(require_system_admin),
) -> TenantQuotaRead:
    with get_session() as session:
        row = session.get(TenantQuota, quota_id)
        if row is None:
            raise HTTPException(status_code=404, detail="quota not found")
        if body.limit_value is not None:
            row.limit_value = body.limit_value
        if body.enabled is not None:
            row.enabled = body.enabled
        session.add(row)
        session.commit()
        session.refresh(row)
        return _to_read(row)


@router.delete("/{quota_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(
    quota_id: uuid.UUID,
    _user: AuthUser = Depends(require_system_admin),
) -> None:
    with get_session() as session:
        row = session.get(TenantQuota, quota_id)
        if row is None:
            raise HTTPException(status_code=404, detail="quota not found")
        session.delete(row)
        session.commit()


@router.get("/{quota_id}/status", response_model=TenantQuotaStatusRead)
def get_status(
    quota_id: uuid.UUID,
    _user: AuthUser = Depends(require_system_admin),
) -> TenantQuotaStatusRead:
    """Return the configured quota plus current usage + exceeded
    flag. The lookup re-queries the usage_events stream every
    call so dashboards see fresh numbers."""
    with get_session() as session:
        row = session.get(TenantQuota, quota_id)
        if row is None:
            raise HTTPException(status_code=404, detail="quota not found")
        return _to_status_read(session, row)
