"""Deployed build identity, for the managed-deployments control plane.

Authenticated on purpose: the public ``/api/status`` deliberately strips
version strings so an unauthenticated scanner cannot fingerprint a
deployment. The control plane calls this with a per-deployment API key
(owner must be an admin; key needs the ``read:audit`` scope), and any
admin can read it in a browser session.
"""

from fastapi import APIRouter, Depends

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.core.auth.base import AuthUser
from backend.core.auth.scopes import require_scopes

router = APIRouter()


@router.get(
    "/build-info",
    dependencies=[Depends(require_scopes("read:audit"))],
)
async def get_build_info(
    _admin: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
) -> dict:
    from backend.config import settings

    return {
        # None on dev stacks (no baked image); the fleet monitor and the
        # UI both treat a null SHA as "reachable, no build identity".
        "git_sha": settings.git_sha or None,
        "api_version": settings.api_version,
    }


__all__ = ["router"]
