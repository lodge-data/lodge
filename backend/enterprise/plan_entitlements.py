"""Route dependencies that narrow an enterprise feature to the caller's plan.

The deployment gate (``backend.enterprise.entitlements``) runs first and still
answers 403 when the feature is off for the whole deployment. These answer
402 with the billing link when the feature is on but the caller's self-serve
organization's plan does not include it (``backend.modules.billing.plan_features``).
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends

from backend.api.auth.dependencies import get_current_user
from backend.core.auth.base import AuthUser
from backend.core.db.session import get_session
from backend.enterprise.api._caller_tenant import caller_tenant_or_none
from backend.modules.billing.plan_features import PlanFeature, ensure_plan_includes


def require_plan_feature(feature: PlanFeature) -> Callable[..., None]:
    """A dependency refusing callers whose organization's plan lacks ``feature``.

    The organization is the caller's own, else the tenant scope an admin
    selected. A principal with neither is not narrowed.
    """

    def _dependency(user: AuthUser = Depends(get_current_user)) -> None:
        tenant_id = caller_tenant_or_none(user)
        if tenant_id is None:
            return
        with get_session() as session:
            ensure_plan_includes(session, tenant_id, feature)

    return _dependency
