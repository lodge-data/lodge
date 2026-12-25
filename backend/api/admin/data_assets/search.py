"""Admin-only search management endpoints.

Hosts the reindex trigger + search analytics rollup. Future:
bootstrap-indices probe, delete-and-recreate for mapping changes,
query-diagnostic passthrough.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlmodel import Session

from backend.api.auth.tenant_capabilities import (
    caller_tenant_capabilities,
    require_tenant_capability,
)
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.clients.search import get_search_client, ping
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ops.audit_log import record_event
from backend.models.access.users import User
from backend.modules.assets import AssetKind
from backend.modules.search.analytics import summarize
from backend.modules.search.bootstrap import ensure_indices
from backend.modules.search.reindex import reindex_all

router = APIRouter(prefix="/admin/search", tags=["admin", "search"])

_SEARCH_CAPABILITY = "tenant.asset.manage"


def _live_tenant_scope(session: Session, principal: AuthUser) -> Optional[uuid.UUID]:
    """Re-validate the caller's authority + tenant against the DB.

    Both endpoints in this router make tenant_id a write- or read-side
    authorization input. A stale JWT (admin demoted, deactivated, or moved
    between tenants) would otherwise let a former admin keep reading or writing
    the old tenant's data for the token's remaining TTL.

    Authority is the route's own capability, re-read live: ``users.is_admin``
    from the row, or a tenant grant of ``tenant.asset.manage``. Checking
    ``is_admin`` alone refused callers the route gate had admitted through a
    grant. The tenant is the AMBIENT tenant (a system operator acting through
    ``X-Tenant-Id`` is administering that tenant), falling back to the row's.

    Returns the tenant to scope to. Raises 401 when the user is missing or
    deactivated, 403 when the authority is gone.
    """
    db_user = session.get(User, parse_actor(principal))
    if db_user is None or not db_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or deactivated",
        )
    tenant_id = get_tenant_id() or db_user.tenant_id
    if not db_user.is_admin and _SEARCH_CAPABILITY not in caller_tenant_capabilities(
        principal, tenant_id=tenant_id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"This action requires the {_SEARCH_CAPABILITY} capability",
        )
    return tenant_id


class ReindexRequest(BaseModel):
    # Optional — callers can scope to a subset of kinds. When
    # empty every registered kind is re-walked.
    kinds: Optional[list[AssetKind]] = None


class KindReindexOut(BaseModel):
    kind: str
    indexed: int
    deleted: int
    failed: int
    # True when the per-kind walk hit ``batch_cap`` and there may
    # be more rows. Admin UI shows "Re-run to continue" when any
    # kind is truncated; each run starts from the current source of
    # truth so operators can repeat the job without stale cursors.
    truncated: bool = False


class ReindexResponse(BaseModel):
    enabled: bool
    total_indexed: int
    total_failed: int
    any_truncated: bool
    per_kind: list[KindReindexOut]


@router.post("/reindex", response_model=ReindexResponse)
def trigger_reindex(
    body: ReindexRequest | None = None,
    admin: AuthUser = Depends(
        require_tenant_capability("tenant.asset.manage", read_tenant_records=True)
    ),
) -> ReindexResponse:
    """Walk every asset kind (or the requested subset) and push
    the current Postgres state into OpenSearch. No-op with a
    zeroed response when OpenSearch is disabled.

    Records an audit event so the admin trail shows who invoked
    the reindex + the scope + the outcome counts — same paper-
    trail convention as every other admin mutation endpoint.
    """
    requested = tuple(body.kinds) if body and body.kinds else None
    client = get_search_client()
    # Bootstrap indices first so a freshly-enabled cluster works on the
    # very first reindex click — the reindex walk targets existing
    # indexes by alias, and a missing alias silently fails the upserts.
    # ensure_indices is idempotent + fail-open per index.
    if client is not None:
        ensure_indices(client)
    with get_session() as session:
        admin_tenant_id = _live_tenant_scope(session, admin)
        result = reindex_all(session, client, only_kinds=requested, tenant_id=admin_tenant_id)
        record_event(
            session=session,
            event_type="admin.search.reindex",
            actor=admin,
            details={
                "enabled": client is not None,
                "requested_kinds": [k.value for k in requested] if requested else None,
                "tenant_id": str(admin_tenant_id) if admin_tenant_id is not None else None,
                "total_indexed": result.total_indexed,
                "total_failed": result.total_failed,
                "any_truncated": result.any_truncated,
            },
        )
    return ReindexResponse(
        enabled=client is not None,
        total_indexed=result.total_indexed,
        total_failed=result.total_failed,
        any_truncated=result.any_truncated,
        per_kind=[
            KindReindexOut(
                kind=r.kind,
                indexed=r.indexed,
                deleted=r.deleted,
                failed=r.failed,
                truncated=r.truncated,
            )
            for r in result.per_kind
        ],
    )


class QueryStatOut(BaseModel):
    q: str
    count: int


class SearchAnalyticsResponse(BaseModel):
    since: datetime
    total_queries: int
    zero_result_queries: int
    unique_users: int
    top_queries: list[QueryStatOut]
    top_zero_result_queries: list[QueryStatOut]
    # 9.11 click-through fields. All default-safe so existing
    # frontend clients that only read the query fields continue
    # to work while the new panel picks up the extra data.
    total_clicks: int = 0
    # Expressed as a float fraction (0-1-ish). ``None`` when the
    # denominator is 0 — the admin UI renders "—" in that case.
    click_through_rate: Optional[float] = None
    top_clicked_queries: list[QueryStatOut] = []


@router.get("/analytics", response_model=SearchAnalyticsResponse)
def search_analytics(
    days: int = Query(default=30, ge=1, le=365),
    top_n: int = Query(default=20, ge=1, le=100),
    admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> SearchAnalyticsResponse:
    """Roll up query-log data for the admin search dashboard.

    ``days`` scopes the window (default 30, max 365 — beyond a
    year, the log is better read offline with a purpose-built
    analytics query). ``top_n`` caps both top-list sizes. The
    rollup is scoped to the admin's own tenant so an admin in one
    tenant cannot read another tenant's query log; with no tenant
    on the principal (legacy single-tenant deployments) the
    rollup falls through to the NULL-tenant rows.
    """
    since = datetime.now(timezone.utc) - timedelta(days=days)
    with get_session() as session:
        admin_tenant_id = _live_tenant_scope(session, admin)
        summary = summarize(session, since=since, top_n=top_n, tenant_id=admin_tenant_id)
    return SearchAnalyticsResponse(
        since=since,
        total_queries=summary.total_queries,
        zero_result_queries=summary.zero_result_queries,
        unique_users=summary.unique_users,
        top_queries=[QueryStatOut(q=s.q, count=s.count) for s in summary.top_queries],
        top_zero_result_queries=[
            QueryStatOut(q=s.q, count=s.count) for s in summary.top_zero_result_queries
        ],
        total_clicks=summary.total_clicks,
        click_through_rate=summary.click_through_rate,
        top_clicked_queries=[
            QueryStatOut(q=s.q, count=s.count) for s in summary.top_clicked_queries
        ],
    )


class SearchStatusResponse(BaseModel):
    enabled: bool
    reachable: bool
    known_kinds: list[str]


@router.get("/status", response_model=SearchStatusResponse)
def search_status(
    _admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> SearchStatusResponse:
    """Snapshot of the search stack for the admin dashboard.

    `enabled` mirrors `settings.opensearch_enabled`; `reachable`
    runs the non-raising ping from the search client helper so the
    dashboard can show "configured but unreachable" as its own
    state. The kinds list is used by the reindex form to render
    per-kind checkboxes without hardcoding the enum frontend-side.
    """
    from backend.config import settings

    client = get_search_client()
    reachable = ping() if client is not None else False
    return SearchStatusResponse(
        enabled=settings.opensearch_enabled,
        reachable=reachable,
        known_kinds=[k.value for k in AssetKind],
    )
