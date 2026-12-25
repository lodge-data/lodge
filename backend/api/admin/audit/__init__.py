"""Admin endpoint for querying the audit log.

Only provides read access. Audit log writes come from internal callers
in `backend/core/ops/audit_log.py`; exposing a write endpoint would
allow attackers to forge events.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlmodel import col, select

from backend.api.auth import is_system_admin_request, require_system_admin
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.enterprise_hooks import require_enterprise_admin_entitlement, require_plan_feature
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ops.audit_chain import verify_chain
from backend.models.audit.logs import AuditLog, AuditLogRead

# Enterprise-plan gate: every route in this router 403s on a
# Business deployment (see backend.enterprise.entitlements).
router = APIRouter(
    prefix="/admin/audit",
    tags=["admin", "audit"],
    dependencies=[
        Depends(require_enterprise_admin_entitlement),
        Depends(require_plan_feature("audit_log")),
    ],
)


# Pre-defined event-type groupings so the admin UI can render single-
# click "show me everything that broke a sign-in" or "show me all the
# IdP-driven role changes" filters without enumerating event_types
# itself. Each category resolves to a SET of event_types that the SQL
# layer matches via WHERE event_type IN (...).
#
# Add new auth events here as they are introduced — the dashboard
# tile and the per-user history view both filter by category, so
# leaving an event type out silently drops it from the operator's view.
AUDIT_CATEGORIES: dict[str, list[str]] = {
    "auth_failures": [
        "login.failure",
        "auth.oidc.rejected",
    ],
    "auth_admin": [
        "admin.user.create",
        "admin.user.update",
        "admin.user.delete",
        "admin.user.role_sync",
        "admin.user.revoke_sessions",
        "scim.user.create",
        "scim.user.upsert",
        "scim.user.patch",
        "scim.user.deactivate",
    ],
    "auth_invitations": [
        "admin.invitation.create",
        "admin.invitation.delete",
    ],
    "auth_sessions": [
        "login.success",
        "logout",
        "admin.user.revoke_sessions",
    ],
    # B10: surface every asset-lifecycle write so operators can answer
    # "who archived/restored/purged X" without grepping the raw dump.
    # Includes connector data purges (the destructive variant + the
    # rebuild + the dry-run audit row).
    "asset_lifecycle": [
        "asset.archive",
        "asset.archived",
        "asset.restore",
        "asset.restored",
        "connector.data.purge",
        "connector.data.purge_dry_run",
        "connector.data.purge_rebuild",
    ],
    # C12: realtime collaboration audit trail. join/disconnect/store
    # events are noisy in aggregate but a tightly-scoped category lets
    # operators investigate "did the writer's session drop before the
    # last save" in isolation.
    "realtime_activity": [
        "realtime.connection.join",
        "realtime.connection.disconnect",
        "realtime.session.create",
        "realtime.document.checkpoint",
        "realtime.document.store",
        "realtime.document.store_failed",
        "admin.realtime.connections.cleanup_stale",
        "admin.realtime.collab_state.repair_empty_ydoc",
    ],
    # Share-link lifecycle. Operators need to answer
    # "who accessed this dataset" and "is someone brute-forcing
    # a password-protected link" without grepping raw logs. Each
    # redeem (success + failure) emits a row; revoke + issue
    # also emit so the audit category is the single answer to
    # "what happened with this share link?".
    "share_access": [
        "share.link.issued",
        "share.link.redeemed",
        "share.link.redeem_failed",
        "share.link.revoked",
    ],
    # Self-hosted model runners execute approved code on operator hosts, so
    # who registered, disabled, or re-keyed a runner and who approved an
    # uploaded model bundle are one category.
    "model_compute": [
        "model.runner.registered",
        "model.runner.disabled",
        "model.runner.token_rotated",
        "model.version.approved",
    ],
}


class PaginatedAuditResponse(BaseModel):
    events: list[AuditLogRead]
    total: int
    offset: int
    limit: int


class AuditChainVerifyResponse(BaseModel):
    """Surface hash-chain integrity to operators.

    ``ok=false`` plus a non-null ``first_tamper_id`` points at
    the earliest row that disagrees with its expected hash —
    mutation, insertion, or deletion anywhere up to that point
    is detectable but not individually localized (the tamper
    cascades to every subsequent row).
    """

    ok: bool
    total_rows: int
    verified_rows: int
    first_tamper_id: Optional[str] = None
    first_tamper_reason: Optional[str] = None


@router.get("/categories")
async def list_audit_categories(
    _admin: AuthUser = Depends(require_tenant_capability("security.audit.read")),
) -> dict[str, list[str]]:
    """Surface the pre-defined event-type groupings so the admin UI can
    render the right quick-filter chips without hard-coding the list."""
    return AUDIT_CATEGORIES


@router.get("", response_model=PaginatedAuditResponse)
def list_audit_events(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    event_type: Optional[str] = Query(default=None),
    event_types: list[str] = Query(default_factory=list),
    category: Optional[str] = Query(
        default=None,
        description=(
            "Pre-defined event-type group (see /admin/audit/categories). "
            "Mutually exclusive with event_type; when both are passed, "
            "event_type wins so a precise lookup overrides the broader filter."
        ),
    ),
    categories: list[str] = Query(default_factory=list),
    actor_email: Optional[str] = Query(default=None),
    outcome: Optional[str] = Query(default=None),
    outcomes: list[str] = Query(default_factory=list),
    target_type: Optional[str] = Query(
        default=None,
        max_length=64,
        description=(
            "Filter to events where ``target_type`` matches this value "
            "(e.g. ``user``, ``project``, ``api_key``). Pass alone to "
            "see every event of that target kind, or combine with "
            "``target_id`` for a specific row's history."
        ),
    ),
    target_id: Optional[str] = Query(
        default=None,
        max_length=256,
        description=(
            "Filter to events where ``target_id`` matches this value. "
            "Use with ``target_type`` for type-safe lookups (an opaque "
            "id collision across ``target_type`` is unlikely but the "
            "type filter eliminates the risk entirely)."
        ),
    ),
    since: Optional[datetime] = Query(default=None),
    until: Optional[datetime] = Query(default=None),
    admin: AuthUser = Depends(require_tenant_capability("security.audit.read")),
) -> PaginatedAuditResponse:
    """List audit events, newest first, with optional filters.

    Filters are combined with AND. `since`/`until` are inclusive-
    exclusive bounds on `created_at` (`since <= created_at < until`).

    ``target_type`` / ``target_id`` answer "what happened to this
    user / project / api_key / etc." — both are indexed at the
    column level so the filter is a fast index scan. Pass either
    alone or together; the combination is AND-joined with the
    rest.

    Tenant scoping: a system admin sees every row. Any other caller sees
    only rows whose ``tenant_id`` equals their own tenant EXACTLY. NULL-tenant
    rows are deployment-level events (chain watermarks, operator actions,
    pre-backfill events) and are never shown to a tenant caller. A caller with
    no resolvable tenant receives an empty page. The tenant predicate is
    applied to both the row query and the count query, before any request
    filter, so no combination of filters can widen it.
    """
    from sqlalchemy import false, func

    tenant_scope: Optional[uuid.UUID] = None
    no_tenant = False
    if not is_system_admin_request(admin):
        tenant_scope = admin.tenant_id if admin.tenant_id is not None else get_tenant_id()
        no_tenant = tenant_scope is None

    with get_session() as session:
        stmt = select(AuditLog)
        count_stmt = select(func.count()).select_from(AuditLog)
        if no_tenant:
            stmt = stmt.where(false())
            count_stmt = count_stmt.where(false())
        elif tenant_scope is not None:
            stmt = stmt.where(col(AuditLog.tenant_id) == tenant_scope)
            count_stmt = count_stmt.where(col(AuditLog.tenant_id) == tenant_scope)

        selected_event_types: list[str] = []
        if event_type:
            selected_event_types.append(event_type)
        selected_event_types.extend(event_types)
        if selected_event_types:
            normalized = sorted({value for value in selected_event_types if value})
            if normalized:
                stmt = stmt.where(col(AuditLog.event_type).in_(normalized))
                count_stmt = count_stmt.where(col(AuditLog.event_type).in_(normalized))
        elif category:
            if category not in AUDIT_CATEGORIES:
                raise HTTPException(
                    status_code=422,
                    detail=f"Unknown audit category: {category}",
                )
            event_types = AUDIT_CATEGORIES[category]
            stmt = stmt.where(col(AuditLog.event_type).in_(event_types))
            count_stmt = count_stmt.where(col(AuditLog.event_type).in_(event_types))
        elif categories:
            unknown_categories = sorted(
                {name for name in categories if name not in AUDIT_CATEGORIES}
            )
            if unknown_categories:
                raise HTTPException(
                    status_code=422,
                    detail=f"Unknown audit categories: {', '.join(unknown_categories)}",
                )
            category_event_types: set[str] = set()
            for name in categories:
                category_event_types.update(AUDIT_CATEGORIES[name])
            if category_event_types:
                stmt = stmt.where(col(AuditLog.event_type).in_(sorted(category_event_types)))
                count_stmt = count_stmt.where(
                    col(AuditLog.event_type).in_(sorted(category_event_types))
                )
        if actor_email:
            stmt = stmt.where(AuditLog.actor_email == actor_email)
            count_stmt = count_stmt.where(AuditLog.actor_email == actor_email)
        selected_outcomes = sorted({value for value in [outcome, *outcomes] if value})
        if selected_outcomes:
            stmt = stmt.where(col(AuditLog.outcome).in_(selected_outcomes))
            count_stmt = count_stmt.where(col(AuditLog.outcome).in_(selected_outcomes))
        if target_type:
            stmt = stmt.where(AuditLog.target_type == target_type)
            count_stmt = count_stmt.where(AuditLog.target_type == target_type)
        if target_id:
            stmt = stmt.where(AuditLog.target_id == target_id)
            count_stmt = count_stmt.where(AuditLog.target_id == target_id)
        if since is not None:
            stmt = stmt.where(AuditLog.created_at >= since)  # type: ignore[operator]
            count_stmt = count_stmt.where(AuditLog.created_at >= since)  # type: ignore[operator]
        if until is not None:
            stmt = stmt.where(AuditLog.created_at < until)  # type: ignore[operator]
            count_stmt = count_stmt.where(AuditLog.created_at < until)  # type: ignore[operator]

        total = int(session.execute(count_stmt).scalar() or 0)

        stmt = stmt.order_by(col(AuditLog.created_at).desc()).offset(offset).limit(limit)
        result = session.exec(stmt)
        rows = result.all()
        return PaginatedAuditResponse(
            events=[AuditLogRead.model_validate(r) for r in rows],
            total=total,
            offset=offset,
            limit=limit,
        )


@router.get("/verify", response_model=AuditChainVerifyResponse)
def verify_audit_chain(
    _admin: AuthUser = Depends(require_system_admin),
) -> AuditChainVerifyResponse:
    """Walk the audit_log hash chain end-to-end and report the
    first tamper, if any. Intended for on-demand compliance
    checks — the full walk is O(N) over audit_log rows, so
    don't poll this in a tight loop.
    """
    with get_session() as session:
        result = verify_chain(session)
    return AuditChainVerifyResponse(
        ok=result.ok,
        total_rows=result.total_rows,
        verified_rows=result.verified_rows,
        first_tamper_id=(str(result.first_tamper_id) if result.first_tamper_id else None),
        first_tamper_reason=result.first_tamper_reason,
    )
