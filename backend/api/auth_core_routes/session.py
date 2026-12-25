"""Session routes for core authentication."""

from __future__ import annotations

import asyncio
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse

from backend.api.auth.dependencies import (
    HOST_TENANT_MISMATCH_DETAIL,
    AuthResponse,
    _clear_auth_cookies,
    _set_auth_cookies,
    get_auth_provider,
    get_current_user,
    outside_host_tenant,
)
from backend.config import settings
from backend.core.auth.base import AuthProvider, AuthToken, AuthUser
from backend.core.enterprise_hooks import resolve_request_host_tenant_async
from backend.modules.analytics.browser_config import DISABLED, BrowserAnalytics, browser_analytics

router = APIRouter()


@router.get("/me", response_model=AuthUser)
async def me(
    request: Request, response: Response, user: AuthUser = Depends(get_current_user)
) -> AuthUser:
    if user.granted_scopes is not None or user.principal_kind != "user":
        return user
    if getattr(request.state, "clear_organization", False):
        response.delete_cookie(f"lodge_org_{user.user_id}")
    return user.model_copy(
        update={
            "organizations": getattr(request.state, "organizations", {}),
            "organization_origin": (settings.frontend_url or settings.cors_origins[0])
            if getattr(request.state, "organization_host", False)
            else None,
        }
    )


def _analytics_for(user: AuthUser) -> BrowserAnalytics:
    from backend.api.deps import get_session

    with get_session() as session:
        return browser_analytics(session, user.tenant_id)


@router.get("/analytics", response_model=BrowserAnalytics)
async def analytics(user: AuthUser = Depends(get_current_user)) -> BrowserAnalytics:
    """The analytics and replay switches the web app reads once a person signs in.

    Kept off ``/me``, which is part of the public API contract and which MCP
    replays on every tool call.
    """
    if user.principal_kind != "user" or not settings.posthog_enabled:
        return DISABLED
    return await asyncio.to_thread(_analytics_for, user)


def _refresh_owner_tenant(refresh_token: str, host_id: uuid.UUID) -> tuple[bool, uuid.UUID | None]:
    """``(known, tenant)`` of the account a refresh token names, read without rotating it.

    ``known`` is false for a token that does not decode as a refresh token;
    ``auth.refresh`` refuses those itself.
    """
    from backend.api.deps import get_session
    from backend.core.auth.tokens import decode_auth_token
    from backend.models.access.users import User

    payload = decode_auth_token(refresh_token)
    if payload is None or payload.get("type") != "refresh":
        return False, None
    try:
        user_id = uuid.UUID(str(payload.get("sub")))
    except ValueError:
        return False, None
    with get_session() as session:
        user = session.get(User, user_id)
        from backend.models.access.users import belongs_to

        return True, host_id if user and user.tenant_id and belongs_to(
            session, user, host_id
        ) else None


async def refresh_session(
    request: Request, auth: AuthProvider
) -> tuple[AuthToken, AuthUser] | JSONResponse:
    """Rotate the browser's refresh cookie into a new session.

    Returns the new tokens and their user, or the 401 to send (with the
    cookies cleared) when the refresh token is missing, foreign to this
    host's tenant, or no longer valid. The caller sets the new cookies.
    """
    refresh_token = request.cookies.get("refresh_token")
    if not refresh_token:
        return JSONResponse(
            {"detail": "No refresh token"}, status_code=status.HTTP_401_UNAUTHORIZED
        )

    host_tenant = await resolve_request_host_tenant_async(request)
    if host_tenant is not None:
        known, owner_tenant = await asyncio.to_thread(
            _refresh_owner_tenant, refresh_token, host_tenant.tenant_id
        )
        if known and outside_host_tenant(owner_tenant, host_tenant.tenant_id):
            # A refresh token from another tenant (or a deployment account)
            # never mints a session on this tenant's domain: refused before
            # anything rotates, with the cookies cleared so the browser signs
            # in afresh. A JSONResponse carries the deletions; a raised
            # HTTPException would drop them.
            rejected = JSONResponse(
                {"detail": HOST_TENANT_MISMATCH_DETAIL}, status_code=status.HTTP_401_UNAUTHORIZED
            )
            _clear_auth_cookies(rejected, request)
            return rejected

    token = await auth.refresh(refresh_token)
    if token is None:
        rejected = JSONResponse(
            {"detail": "Invalid or expired refresh token"},
            status_code=status.HTTP_401_UNAUTHORIZED,
        )
        _clear_auth_cookies(rejected, request)
        return rejected

    user = await auth.validate_access_token(token.access_token)
    if user is None:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # Refresh rotates the refresh token; revoke the old
    # session row by its hash and write a new row for the rotated
    # pair so /auth/me/sessions stays accurate.
    import backend.core.auth.sessions as _sessions
    from backend.api.deps import get_session as _get_session

    with _get_session() as _sessions_session:
        _sessions.revoke_session_by_refresh_token(_sessions_session, refresh_token=refresh_token)
        _sessions.record_session(
            _sessions_session,
            user_id=uuid.UUID(user.user_id),
            refresh_token=token.refresh_token,
            user_agent=request.headers.get("user-agent"),
            ip_address=request.client.host if request.client else None,
            auth_method="refresh",
        )
    from backend.api.auth.memberships import resolve_session

    return token, await resolve_session(user, request)


@router.post("/refresh", response_model=AuthResponse)
async def refresh(
    request: Request,
    response: Response,
    auth: AuthProvider = Depends(get_auth_provider),
) -> AuthResponse | JSONResponse:
    refreshed = await refresh_session(request, auth)
    if isinstance(refreshed, JSONResponse):
        if not request.cookies.get("refresh_token"):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="No refresh token")
        return refreshed
    token, user = refreshed
    _set_auth_cookies(response, token, request)
    return AuthResponse(
        user_id=user.user_id,
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
        tenant_id=user.tenant_id,
        force_password_change=user.force_password_change,
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    auth: AuthProvider = Depends(get_auth_provider),
) -> None:
    from backend.api.deps import get_session
    from backend.core.ops.audit_log import record_event

    access = request.cookies.get("access_token")
    refresh = request.cookies.get("refresh_token")

    # Resolve the actor (if any) BEFORE revoking the token so we can
    # attribute the logout to the user in the audit log.
    actor = None
    revocation_failed = False
    from backend.core.auth.tokens import RedisRevocationUnavailable

    if access:
        actor = await auth.validate_access_token(access)
        try:
            await auth.revoke(access)
        except RedisRevocationUnavailable:
            # Logout always succeeds from the user's perspective -
            # cookies clear regardless. Tracking the failure so the
            # audit event can flag a partial revocation; the token
            # remains valid for the rest of its TTL.
            revocation_failed = True
    if refresh:
        try:
            await auth.revoke(refresh)
        except RedisRevocationUnavailable:
            revocation_failed = True

    _clear_auth_cookies(response, request)

    # Stamp the session row's revoked_at so /auth/me/sessions
    # stops listing this device. Best-effort - the auth cookies are
    # already cleared from the user's perspective, so a missing row
    # (a session created before session tracking existed) doesn't deserve a 500.
    if refresh:
        import backend.core.auth.sessions as _sessions

        with get_session() as _sess_db:
            _sessions.revoke_session_by_refresh_token(_sess_db, refresh_token=refresh)

    if actor is not None:
        # Hosted apps a member opened as themselves stop working with the
        # Lodge session, not up to ten minutes later.
        from backend.modules.public_apps.viewer_sessions import revoke_member_sessions

        with get_session() as _apps_db:
            revoke_member_sessions(_apps_db, user_id=uuid.UUID(actor.user_id))
            _apps_db.commit()

    if actor is not None:
        with get_session() as session:
            record_event(
                session=session,
                event_type="logout",
                actor=actor,
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
                details={"revocation_failed": True} if revocation_failed else None,
            )


__all__ = ["logout", "me", "refresh", "router"]
