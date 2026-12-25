"""Admin session-management endpoints.

GET    /admin/users/{user_id}/sessions             list a user's active sessions
DELETE /admin/users/{user_id}/sessions             force-logout (revokes all)
DELETE /admin/users/{user_id}/sessions/{session_id} revoke a single session

The admin force-logout pairs with the existing
``revoke_all_sessions_for_user`` Redis helper — the per-user
min-iat watermark is bumped AND the visible rows get
``revoked_at`` stamps.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

import backend.core.auth.sessions as session_service
from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.auth.tokens import (
    RedisRevocationUnavailable,
    revoke_all_sessions_for_user,
)
from backend.core.ops.audit_log import record_event
from backend.models.access.sessions import AuthSessionRead

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/users/{user_id}/sessions", response_model=list[AuthSessionRead])
def list_user_sessions(
    user_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
):
    """Return the target user's active sessions for the admin panel.
    Sessions revoked > N days ago are dropped from the active list
    by virtue of revoked_at filtering — for a full history use the
    audit log."""
    with get_session() as session:
        rows = session_service.list_active_for_user(session, user_id=user_id)
        return [AuthSessionRead.model_validate(r) for r in rows]


@router.delete(
    "/users/{user_id}/sessions",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def force_logout_user(
    user_id: uuid.UUID,
    request: Request,
    admin: AuthUser = Depends(require_system_admin),
) -> Response:
    """Admin force-logout: bumps the per-user min-iat watermark in
    Redis (closes every live JWT) AND stamps revoked_at on every
    visible row (so /auth/me/sessions shows nothing for the target
    user immediately).

    Returns 503 when Redis is unreachable so the operator sees the
    failure rather than a falsely-quiet 204.
    """
    try:
        await revoke_all_sessions_for_user(str(user_id))
    except RedisRevocationUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Session-revocation store is unavailable; please retry shortly.",
        ) from exc
    with get_session() as session:
        revoked = session_service.revoke_all_for_user_admin(session, user_id=user_id)
        record_event(
            session=session,
            event_type="admin.user.revoke_sessions",
            actor=admin,
            target_type="user",
            target_id=str(user_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"reason": "admin_force_logout", "revoked_count": revoked},
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/users/{user_id}/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def admin_revoke_one_session(
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    request: Request,
    admin: AuthUser = Depends(require_system_admin),
) -> Response:
    """Admin-targeted single-session revocation. The lookup is
    constrained to ``user_id`` so a malformed admin URL (session id
    from another user) returns 404 rather than silently revoking
    something else.
    """
    with get_session() as session:
        row = session_service.get_session_by_id(session, user_id=user_id, session_id=session_id)
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Session not found for this user.",
            )
        session_service.revoke_session_row(session, row=row)
        record_event(
            session=session,
            event_type="admin.user.revoke_session",
            actor=admin,
            target_type="user",
            target_id=str(user_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "session_id": str(session_id),
                "reason": "admin_force_logout",
            },
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


__all__ = ["router"]
