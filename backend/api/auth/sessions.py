"""Visible self-service auth session routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from backend.api.auth.dependencies import _clear_auth_cookies, get_current_user
from backend.core.auth.base import AuthUser

router = APIRouter()


@router.post("/me/sessions/revoke-all", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_all_my_sessions(
    request: Request,
    response: Response,
    user: AuthUser = Depends(get_current_user),
) -> None:
    """User-self "log me out everywhere" — invalidate every active
    session for the caller, INCLUDING the current one.

    Bumps the user's ``min_iat`` watermark in Redis so every JWT
    issued before this call (with iat < watermark) fails the next
    validation pass. The caller's current cookies are also cleared
    so the browser doesn't keep sending a now-invalid token until
    its TTL natural-expires.

    Use case: "I logged in from a public computer and forgot to
    sign out" / "I think someone has my password — log me out
    everywhere." The frontend handles the next-request-401 by
    redirecting to the login page; clearing cookies here saves
    the user that round-trip.

    Audit emits ``admin.user.revoke_sessions`` with
    ``details={"reason": "self"}`` so SOC2 reviewers can
    distinguish admin-initiated revocations from self-service
    ones in the same audit category.

    Differs from ``POST /auth/logout`` which only revokes THIS
    session's tokens (jti-blocklist). The watermark mechanism
    here closes every other live token for this user too.
    """
    from backend.api.deps import get_session
    from backend.core.auth.tokens import (
        RedisRevocationUnavailable,
        revoke_all_sessions_for_user,
    )
    from backend.core.ops.audit_log import record_event

    try:
        await revoke_all_sessions_for_user(user.user_id)
    except RedisRevocationUnavailable as exc:
        # Surface the failure rather than silently 204 — the user
        # explicitly asked to be signed out everywhere; lying about
        # success while their other sessions remain live is a
        # security UX failure. Same posture as the admin endpoint.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Session-revocation store is unavailable; please retry shortly.",
        ) from exc

    _clear_auth_cookies(response, request)

    with get_session() as session:
        import backend.core.auth.sessions as _sessions

        _sessions.revoke_all_for_user_admin(session, user_id=uuid.UUID(user.user_id))
        record_event(
            session=session,
            event_type="admin.user.revoke_sessions",
            actor=user,
            target_type="user",
            target_id=user.user_id,
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"reason": "self"},
        )


# ---------------------------------------------------------------------------
# Visible session management
# ---------------------------------------------------------------------------


@router.get("/me/sessions")
def list_my_sessions(
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> list[dict]:
    """Return the calling user's active sessions, marking which one
    is "current" so the frontend can label it ("This device — keep
    me signed in").

    Older sessions may not have rows; the listing only contains
    sessions that have signed in (or refreshed) since the session-table
    migration ran.
    """
    import backend.core.auth.sessions as _sessions
    from backend.api.deps import get_session
    from backend.core.auth.tokens import token_hash
    from backend.models.access.sessions import AuthSessionRead

    refresh_cookie = request.cookies.get("refresh_token") or ""
    current_hash = token_hash(refresh_cookie) if refresh_cookie else None

    with get_session() as session:
        rows = _sessions.list_active_for_user(session, user_id=uuid.UUID(user.user_id))
        return [
            {
                **AuthSessionRead.model_validate(row).model_dump(mode="json"),
                "is_current": (current_hash is not None and row.refresh_token_hash == current_hash),
            }
            for row in rows
        ]


@router.delete(
    "/me/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def revoke_my_session(
    session_id: uuid.UUID,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Revoke a single session by its row id. Cross-user safety: the
    helper filters by both id and user_id so a user cannot probe
    another user's row id. The Redis side is left to the global
    user-watermark check at next access-token validation. Operators
    can rotate the user's password if they want a tighter response.
    """
    import backend.core.auth.sessions as _sessions
    from backend.api.deps import get_session
    from backend.core.ops.audit_log import record_event

    with get_session() as session:
        row = _sessions.get_session_by_id(
            session, user_id=uuid.UUID(user.user_id), session_id=session_id
        )
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Session not found.",
            )
        _sessions.revoke_session_row(session, row=row)
        record_event(
            session=session,
            event_type="admin.user.revoke_session",
            actor=user,
            target_type="user",
            target_id=user.user_id,
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"session_id": str(session_id), "reason": "self"},
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/me/sessions/revoke-others",
    status_code=status.HTTP_204_NO_CONTENT,
)
def revoke_my_other_sessions(
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Revoke every active session for the caller EXCEPT the
    calling one. Use case: user clicked "log out everywhere else"
    but wants to stay signed in on the current device.

    The current-session preservation works only when a refresh-token
    cookie is present; without it the helper falls back to revoking
    ALL sessions (same as ``revoke-all``).
    """
    import backend.core.auth.sessions as _sessions
    from backend.api.deps import get_session
    from backend.core.ops.audit_log import record_event

    refresh_cookie = request.cookies.get("refresh_token")
    with get_session() as session:
        revoked = _sessions.revoke_all_for_user(
            session,
            user_id=uuid.UUID(user.user_id),
            except_refresh_token=refresh_cookie,
        )
        record_event(
            session=session,
            event_type="admin.user.revoke_sessions",
            actor=user,
            target_type="user",
            target_id=user.user_id,
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"reason": "self_others", "revoked_count": revoked},
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
