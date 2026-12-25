"""Deployment-plan entitlements, readable by any admin.

Deliberately a separate router from ``platform/config.py``: that file
is on the operator-only (require_system_admin) contract list, while
this endpoint must be tenant-admin readable so the admin UI can hide
Enterprise-only surfaces on Business deployments. Enforcement stays
server-side in the per-surface gates; this endpoint only drives
display.
"""

import uuid

from fastapi import APIRouter, Depends

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.core.auth.base import AuthUser
from backend.core.auth.caller_tenant import caller_tenant_or_none

router = APIRouter()


def deployment_entitlements(tenant_id: uuid.UUID | None = None) -> dict:
    """The entitlements the caller's organization has; display-only, enforcement is per surface.

    The deployment's plan decides what exists at all. A self-serve
    organization (``tenant_id``) gets only what its own plan adds on top
    (``backend.modules.billing.plan_features``): ``audit_log`` and
    ``compliance`` split those surfaces out of ``enterprise_admin``, which
    stays on for the billing and usage pages every plan has.
    """
    from backend.api.deps import get_session
    from backend.config import settings
    from backend.core.enterprise_hooks import (
        audit_destinations_entitled,
        enterprise_admin_entitled,
        enterprise_enabled,
        lodge_ai_scoring_entitled,
        scim_entitled,
        sso_entitled,
    )
    from backend.models.tenants.tenants import Tenant
    from backend.modules.billing.plan_features import plan_feature_flags

    tenant = None
    if tenant_id is not None:
        with get_session() as session:
            tenant = session.get(Tenant, tenant_id)
    plan = plan_feature_flags(tenant)
    enterprise_admin = enterprise_admin_entitled()
    return {
        "deployment_plan": settings.deployment_plan if enterprise_enabled() else "community",
        # The organization's self-serve plan, or "enterprise"; drives upgrade copy.
        "organization_plan": tenant.plan if tenant is not None else None,
        "sso": sso_entitled() and plan["sso"],
        "scim": scim_entitled() and plan["scim"],
        "audit_destinations": audit_destinations_entitled() and plan["audit_streaming"],
        "lodge_ai_scoring": lodge_ai_scoring_entitled(),
        # The Enterprise operator/compliance admin suite (tenants,
        # authentication, billing, audit/compliance reports); the
        # matching routers 403 via require_enterprise_admin_entitlement.
        "enterprise_admin": enterprise_admin,
        "audit_log": enterprise_admin and plan["audit_log"],
        "compliance": enterprise_admin and plan["compliance"],
    }


@router.get("/entitlements")
def get_entitlements(
    admin: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
) -> dict:
    return deployment_entitlements(caller_tenant_or_none(admin))


__all__ = ["deployment_entitlements", "router"]
