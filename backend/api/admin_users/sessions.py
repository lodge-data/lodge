"""Admin user session revocation route."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status

from backend.api.admin_users.common import require_admin_authority_over
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import assert_row_tenant_visible, get_or_404, get_session
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.access.users import User

router = APIRouter()


@router.post(
    "/users/{user_id}/revoke-sessions",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def revoke_user_sessions(
    user_id: uuid.UUID,
    request: Request,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> None:
    """Invalidate every active session for a user in one stroke."""
    if str(user_id) == _admin.user_id:
        raise HTTPException(
            status_code=400,
            detail="Cannot revoke your own sessions; sign out instead.",
        )

    from backend.core.auth.tokens import (
        RedisRevocationUnavailable,
        revoke_all_sessions_for_user,
    )

    with get_session() as session:
        user = get_or_404(session, User, user_id, detail="User not found")
        assert_row_tenant_visible(user.tenant_id, detail="User not found")
        require_admin_authority_over(session, _admin, user)
        target_email = user.email

    try:
        await revoke_all_sessions_for_user(str(user_id))
    except RedisRevocationUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Session-revocation store is unavailable; please retry shortly.",
        ) from exc
    with get_session() as session:
        record_event(
            session=session,
            event_type="admin.user.revoke_sessions",
            actor=_admin,
            target_type="user",
            target_id=str(user_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"email": target_email},
        )
