"""Idle API key revocation route."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.api.api_keys.schemas import RevokeIdleRequest, RevokeIdleResponse
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.api_keys import revoke_idle_keys

router = APIRouter(prefix="/api-keys", tags=["api-keys"])


@router.post("/revoke-idle", response_model=RevokeIdleResponse)
def post_revoke_idle(
    body: RevokeIdleRequest,
    user: AuthUser = Depends(require_tenant_capability("tenant.credential.manage")),
) -> RevokeIdleResponse:
    actor = parse_actor(user)
    with get_session() as session:
        revoked = revoke_idle_keys(
            session,
            idle_days=body.idle_days,
            actor_id=actor,
            principal_tenant_id=get_tenant_id(),
        )
        session.commit()
    return RevokeIdleResponse(
        revoked_count=len(revoked),
        revoked_ids=[row.id for row in revoked],
    )


__all__ = ["post_revoke_idle", "router"]
