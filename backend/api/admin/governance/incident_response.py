"""Admin incident-response bundle endpoint (M12).

Synchronous bundle export keyed by time window + optional asset
scope. The export is itself audited via ``admin.incident.bundle_exported``
so the export action lands in the tamper-evident chain alongside
the events it captures.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import caller_tenant_scope, get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.auth.system_admin import is_system_admin_request
from backend.core.ops.audit_log import record_event
from backend.modules.incident_response import build_incident_bundle

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/incident-bundles", tags=["admin", "incident-response"])


# Hard cap on the time window. The bundle aggregator caps at
# 5000 audit rows internally, but a request for a 5-year window
# would still walk Postgres' index range. Refuse anything wider
# than 90 days at the API layer; operators investigating a longer
# horizon make multiple narrower requests.
_MAX_WINDOW_DAYS = 90


class BundleRequest(BaseModel):
    """Body shape for ``POST /admin/incident-bundles``.

    ``started_at`` / ``ended_at`` are required. Optional asset
    scope adds version + publication lineage to the bundle.
    """

    started_at: datetime = Field(description="Inclusive start of the audit-log window (UTC).")
    ended_at: datetime = Field(description="Inclusive end of the audit-log window (UTC).")
    asset_kind: Optional[str] = Field(default=None, max_length=64)
    asset_id: Optional[uuid.UUID] = None


class BundleResponse(BaseModel):
    started_at: str
    ended_at: str
    tenant_scope: Optional[str]
    asset_kind: Optional[str]
    asset_id: Optional[str]
    audit_entries: list[dict[str, Any]]
    audit_count: int
    audit_truncated: bool
    config: Optional[dict[str, Any]]
    asset_lineage: list[dict[str, Any]]
    asset_lineage_truncated: bool


@router.post("", response_model=BundleResponse, status_code=status.HTTP_201_CREATED)
def export_incident_bundle(
    body: BundleRequest,
    user: AuthUser = Depends(require_tenant_capability("tenant.governance.manage")),
) -> BundleResponse:
    """Build + return a per-incident forensic bundle.

    Tenant scoping mirrors the rest of the admin surface:
    sysadmins see cross-tenant; everyone else sees their own tenant's rows
    only (deployment-level NULL-tenant rows stay operator-only).

    Validates the time window before computing — a malformed
    request fails fast rather than triggering a wide scan.
    Emits ``admin.incident.bundle_exported`` audit so the export
    is itself recorded.
    """
    # Coerce naive datetimes to UTC. Clients sometimes send
    # ``datetime.utcnow().isoformat()`` without a timezone marker;
    # treating those as UTC is more forgiving than rejecting.
    started_at = body.started_at
    ended_at = body.ended_at
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    if ended_at.tzinfo is None:
        ended_at = ended_at.replace(tzinfo=timezone.utc)

    if started_at > ended_at:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="started_at must be <= ended_at",
        )
    window = ended_at - started_at
    if window > timedelta(days=_MAX_WINDOW_DAYS):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"window exceeds {_MAX_WINDOW_DAYS}-day cap; split into multiple narrower requests"
            ),
        )

    # Asset scope: both fields together or neither.
    if (body.asset_kind is None) != (body.asset_id is None):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="asset_kind and asset_id must be provided together",
        )

    actor = parse_actor(user)
    # A system admin exports across tenants; anyone else is confined to their
    # own tenant exactly. ``None`` means "every tenant" to the bundle builder,
    # so a caller with no resolvable tenant is refused rather than handed it.
    scope: Optional[uuid.UUID]
    if is_system_admin_request(user):
        scope = None
    else:
        scope = caller_tenant_scope(user)
        if scope is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Incident bundles are scoped to a tenant; no tenant resolves for you.",
            )
    with get_session() as session:
        bundle = build_incident_bundle(
            session,
            started_at=started_at,
            ended_at=ended_at,
            tenant_id=scope,
            asset_kind=body.asset_kind,
            asset_id=body.asset_id,
        )
        record_event(
            session=session,
            event_type="admin.incident.bundle_exported",
            actor=user,
            target_type=body.asset_kind,
            target_id=str(body.asset_id) if body.asset_id else None,
            details={
                "actor_id": str(actor),
                "tenant_scope": str(scope) if scope else None,
                "started_at": started_at.isoformat(),
                "ended_at": ended_at.isoformat(),
                "audit_count": len(bundle.audit_entries),
                "audit_truncated": bundle.audit_truncated,
                "asset_lineage_count": len(bundle.asset_lineage),
                "asset_lineage_truncated": bundle.asset_lineage_truncated,
            },
        )
    payload = bundle.to_dict()
    return BundleResponse(**payload)


__all__ = ["router"]
