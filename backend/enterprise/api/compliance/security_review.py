"""Admin security-review screen endpoint (M11).

Single-call rollup of every active capability surface in a
tenant — service accounts, API keys, webhooks, share links,
embed tokens, audit destinations — used by the admin UI's
``/admin/security-review`` page and SOC 2 audit evidence
collection.

Read-only, tenant-scoped, audit-emitting.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from backend.api.auth import is_system_admin_request
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import caller_tenant_scope, get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.enterprise_hooks import require_enterprise_admin_entitlement, require_plan_feature
from backend.core.ops.audit_log import record_event
from backend.modules.security_review import collect_security_review, empty_security_review

logger = logging.getLogger(__name__)

# Enterprise-plan gate: every route in this router 403s on a
# Business deployment (see backend.enterprise.entitlements).
router = APIRouter(
    prefix="/admin/security-review",
    tags=["admin", "security"],
    dependencies=[
        Depends(require_enterprise_admin_entitlement),
        Depends(require_plan_feature("compliance")),
    ],
)


class CategoryResponse(BaseModel):
    label: str
    active_count: int
    items: list[dict[str, Any]]
    truncated: bool


class SecurityReviewResponse(BaseModel):
    tenant_id: Optional[str]
    collected_at: str
    total_active: int
    categories: list[CategoryResponse]


@router.get("", response_model=SecurityReviewResponse)
def get_security_review(
    user: AuthUser = Depends(require_tenant_capability("tenant.governance.manage")),
) -> SecurityReviewResponse:
    """Return the per-tenant capability-surface rollup.

    Tenant scoping mirrors the rest of the admin surface:
    system admins see every row across every tenant; every other
    caller sees exactly their own tenant's rows (never deployment-level
    NULL-tenant rows), and a caller whose tenant does not resolve sees
    an empty review.

    Emits ``admin.security.review`` audit event so polls of this
    surface are themselves recorded — operators auditing the
    audit trail can see who looked at the security inventory and
    when.
    """
    actor = parse_actor(user)
    system_admin = is_system_admin_request(user)
    scope: Optional[uuid.UUID] = None if system_admin else caller_tenant_scope(user)
    with get_session() as session:
        if not system_admin and scope is None:
            report = empty_security_review()
        else:
            report = collect_security_review(session, tenant_id=scope)
        record_event(
            session=session,
            event_type="admin.security.review",
            actor=user,
            details={
                "actor_id": str(actor),
                "tenant_scope": str(scope) if scope else None,
                "total_active": report.total_active,
                "by_category": {c.label: c.active_count for c in report.categories},
            },
        )
    payload = report.to_dict()
    return SecurityReviewResponse(
        tenant_id=payload["tenant_id"],
        collected_at=payload["collected_at"],
        total_active=payload["total_active"],
        categories=[CategoryResponse(**c) for c in payload["categories"]],
    )


__all__ = ["router"]
