"""What the caller may administer, so the admin UI shows exactly that.

The admin shell used to decide visibility from two booleans on ``/auth/me``
(``is_admin`` and whether ``tenant_id`` is NULL). Tenant roles are grantable, so
those two booleans no longer describe the population the route gates admit: a
user holding a tenant grant passed ``require_tenant_capability`` but could not
reach the admin area, and a tenant admin was shown pages whose backend refused
them. This answers with the same predicates the gates evaluate.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends

from backend.api.admin.platform.entitlements import deployment_entitlements
from backend.api.auth.dependencies import get_current_user
from backend.api.auth.tenant_capabilities import caller_tenant_capabilities
from backend.api.response_docs import OpenResponse
from backend.core.auth.base import AuthUser
from backend.core.auth.caller_tenant import caller_tenant_or_none
from backend.core.auth.system_admin import is_system_admin_request
from backend.core.authz.capabilities import TENANT_CAPABILITIES

router = APIRouter()


class AdminAccess(OpenResponse):
    # ``require_system_admin`` admits this caller (cross-tenant operator surfaces).
    system_admin: bool
    # ``require_administrator`` admits this caller: the admin-equivalent writes
    # (identity, mail and model routing, account takeover) no grant confers.
    administrator: bool
    # Every tenant capability ``require_tenant_capability`` admits this caller
    # for, in the ambient tenant. Sorted for a stable wire shape.
    tenant_capabilities: list[str]
    # The entitlements of the caller's organization: the deployment's plan
    # narrowed by a self-serve organization's own (GET /admin/entitlements). Carried here
    # so a caller whose grant lacks tenant.settings.read still gets an accurate
    # answer instead of the UI guessing.
    entitlements: dict[str, Any]
    # The caller holds authority (clear, classify, declassify) over at least one
    # marking. Conferred by the marking's own authority rows, not a capability, so
    # it can be true for someone holding no tenant grant at all.
    marking_operator: bool


def _operates_a_marking(user: AuthUser) -> bool:
    if user.principal_kind != "user" or user.granted_scopes is not None:
        return False
    try:
        user_id = uuid.UUID(str(user.user_id))
    except (TypeError, ValueError):
        return False
    from backend.api.deps import get_session
    from backend.core.middleware.tenant_context import get_tenant_id
    from backend.modules.permissions.data_access.marking_operator import (
        list_my_marking_approvals,
        list_operated_markings,
    )

    with get_session() as session:
        tenant = get_tenant_id()
        return bool(
            list_operated_markings(session, user_id, tenant_id=tenant, limit=1)["total"]
            or list_my_marking_approvals(session, user_id, tenant_id=tenant, limit=1)["total"]
        )


def admin_access_for(user: AuthUser) -> AdminAccess:
    """Mirror ``has_tenant_capability``: ``is_admin`` short-circuits to every capability."""
    if user.is_admin:
        held = TENANT_CAPABILITIES
    else:
        held = caller_tenant_capabilities(user)
    return AdminAccess(
        system_admin=is_system_admin_request(user),
        administrator="tenant.administer" in held,
        tenant_capabilities=sorted(str(capability) for capability in held),
        entitlements=deployment_entitlements(caller_tenant_or_none(user)) if held else {},
        marking_operator=_operates_a_marking(user),
    )


@router.get("/me/admin-access", response_model=AdminAccess)
def my_admin_access(user: AuthUser = Depends(get_current_user)) -> AdminAccess:
    """Return the administrative authority the caller holds right now."""
    return admin_access_for(user)


__all__ = ["AdminAccess", "admin_access_for", "my_admin_access", "router"]
