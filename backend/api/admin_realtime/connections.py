"""Admin realtime connection metrics and cleanup routes."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, status
from sqlalchemy import func
from sqlmodel import col, select

from backend.api.admin_realtime.schemas import (
    RealtimeConnectionMetric,
    RealtimeConnectionMetricsResponse,
    RealtimeStaleCleanupResponse,
)
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import apply_tenant_filter
from backend.core.ops.audit_log import record_event
from backend.models.communications.realtime_connections import RealtimeConnection
from backend.models.projects.projects import Project

router = APIRouter()


def _stale_cutoff(stale_after_seconds: int) -> tuple[datetime, int]:
    bounded_seconds = max(1, min(stale_after_seconds, 86_400))
    return datetime.now(timezone.utc) - timedelta(seconds=bounded_seconds), bounded_seconds


@router.get(
    "/connections/metrics",
    response_model=RealtimeConnectionMetricsResponse,
    status_code=status.HTTP_200_OK,
)
def realtime_connection_metrics(
    stale_after_seconds: int = 300,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.realtime.manage")),
) -> RealtimeConnectionMetricsResponse:
    cutoff, bounded_seconds = _stale_cutoff(stale_after_seconds)
    with get_session() as session:
        # Tenant-scoped admins see only their tenant's connections; a
        # system admin (no ambient tenant) sees every tenant's.
        metrics_stmt = apply_tenant_filter(
            select(
                RealtimeConnection.tenant_id,
                RealtimeConnection.project_id,
                Project.name,
                func.count(col(RealtimeConnection.id)),
            )
            .join(Project, col(Project.id) == col(RealtimeConnection.project_id))
            .where(col(RealtimeConnection.disconnected_at).is_(None))
            .where(col(RealtimeConnection.last_seen_at) >= cutoff)
            .group_by(
                col(RealtimeConnection.tenant_id),
                col(RealtimeConnection.project_id),
                col(Project.name),
            )
            .order_by(col(Project.name)),
            RealtimeConnection,
        )
        rows = session.exec(metrics_stmt).all()
        metrics = [
            RealtimeConnectionMetric(
                tenant_id=tenant_id,
                project_id=project_id,
                project_name=project_name,
                active_connections=count,
            )
            for tenant_id, project_id, project_name, count in rows
        ]
    return RealtimeConnectionMetricsResponse(
        checked_at=datetime.now(timezone.utc),
        stale_after_seconds=bounded_seconds,
        active_connections=sum(row.active_connections for row in metrics),
        by_project=metrics,
    )


@router.post(
    "/connections/cleanup-stale",
    response_model=RealtimeStaleCleanupResponse,
    status_code=status.HTTP_200_OK,
)
def cleanup_stale_realtime_connections(
    stale_after_seconds: int = 300,
    admin: AuthUser = Depends(require_tenant_capability("tenant.realtime.manage")),
) -> RealtimeStaleCleanupResponse:
    cutoff, bounded_seconds = _stale_cutoff(stale_after_seconds)
    now = datetime.now(timezone.utc)
    with get_session() as session:
        # Confine the cleanup to the caller's tenant; a system admin
        # (no ambient tenant) sweeps every tenant's stale connections.
        stale_stmt = apply_tenant_filter(
            select(RealtimeConnection)
            .where(col(RealtimeConnection.disconnected_at).is_(None))
            .where(RealtimeConnection.last_seen_at < cutoff),
            RealtimeConnection,
        )
        rows = session.scalars(stale_stmt).all()
        for row in rows:
            row.disconnected_at = now
            row.disconnect_reason = "stale_cleanup"
            session.add(row)
        session.commit()
        record_event(
            session=session,
            event_type="admin.realtime.connections.cleanup_stale",
            actor=admin,
            target_type="realtime_connection",
            target_id="batch",
            details={
                "cleaned": len(rows),
                "cutoff": cutoff.isoformat(),
                "stale_after_seconds": bounded_seconds,
            },
        )
        session.commit()
    return RealtimeStaleCleanupResponse(cutoff=cutoff, cleaned=len(rows))
