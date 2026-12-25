"""Password setup and change routes."""

from __future__ import annotations

import uuid

from anyio import from_thread
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from backend.api.auth.dependencies import (
    AuthResponse,
    ChangePasswordRequest,
    PasswordSetupRequest,
    PasswordSetupResponse,
    _set_auth_cookies,
    get_auth_provider,
    get_current_user,
)
from backend.core.auth.base import AuthProvider, AuthUser

router = APIRouter()


class ResetRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)


@router.post("/password-reset", status_code=202)
def request_password_reset(
    body: ResetRequest, request: Request, background: BackgroundTasks
) -> dict[str, str]:
    from backend.core.auth.password_reset import check_reset_rate, deliver_reset
    from backend.core.enterprise_hooks import resolve_request_host_tenant

    email = body.email.strip().lower()
    check_reset_rate(email, request.client.host if request.client else "unknown")
    host = resolve_request_host_tenant(request)
    background.add_task(deliver_reset, email, host.tenant_id if host else None)
    return {"message": "If this account can reset its password, a link will arrive by email."}


@router.post("/password-setup", response_model=PasswordSetupResponse)
def complete_password_setup(
    body: PasswordSetupRequest,
    request: Request,
) -> PasswordSetupResponse:
    from backend.api.deps import get_session
    from backend.core.auth.password_setup import (
        InvalidPasswordSetupToken,
        PasswordPolicyError,
        consume_password_setup_token,
    )
    from backend.core.ops.audit_log import record_event

    with get_session() as session:
        try:
            user = consume_password_setup_token(
                session,
                token=body.token,
                password=body.password,
            )
        except PasswordPolicyError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        except InvalidPasswordSetupToken as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        if body.token.startswith("reset."):
            from backend.core.auth.sessions import revoke_all_for_user_admin
            from backend.core.auth.tokens import (
                RedisRevocationUnavailable,
                revoke_all_sessions_for_user,
            )

            try:
                from_thread.run(revoke_all_sessions_for_user, str(user.id))
            except RedisRevocationUnavailable as exc:
                session.rollback()
                raise HTTPException(status_code=503, detail="Please retry shortly.") from exc
            revoke_all_for_user_admin(session, user_id=user.id)
        session.commit()
        session.refresh(user)
        record_event(
            session=session,
            event_type="auth.password_setup.completed",
            actor_email=user.email,
            target_type="user",
            target_id=str(user.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )
        return PasswordSetupResponse(email=user.email)


@router.post("/change-password", response_model=AuthResponse)
async def change_password(
    body: ChangePasswordRequest,
    request: Request,
    response: Response,
    user: AuthUser = Depends(get_current_user),
    auth: AuthProvider = Depends(get_auth_provider),
) -> AuthResponse:
    import backend.core.auth.sessions as _sessions
    import backend.core.auth.tokens as _tokens
    from backend.api.deps import get_session
    from backend.core.auth.local import hash_password, verify_password
    from backend.core.auth.password_setup import PasswordPolicyError, validate_new_password
    from backend.core.auth.tokens import RedisRevocationUnavailable
    from backend.core.ops.audit_log import record_event
    from backend.models.access.users import User

    try:
        validate_new_password(body.new_password)
    except PasswordPolicyError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    old_refresh = request.cookies.get("refresh_token")

    with get_session() as session:
        user_row = session.get(User, uuid.UUID(user.user_id))
        if user_row is None or not user_row.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found",
            )
        if user_row.auth_provider != "local" or not user_row.hashed_password:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Password changes are only available for local password users.",
            )
        if not verify_password(body.current_password, user_row.hashed_password):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Current password is incorrect.",
            )
        if old_refresh:
            try:
                await auth.revoke(old_refresh)
            except RedisRevocationUnavailable as exc:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Session-revocation store is unavailable; please retry shortly.",
                ) from exc

        try:
            watermark = await _tokens.revoke_all_sessions_for_user(str(user_row.id))
        except RedisRevocationUnavailable as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Session-revocation store is unavailable; please retry shortly.",
            ) from exc

        was_forced = bool(user_row.force_password_change)
        user_row.hashed_password = hash_password(body.new_password)
        user_row.force_password_change = False
        session.add(user_row)
        session.commit()
        # The new session below must not be caught by the revocation above.
        await _tokens.wait_until_newer_than_revocation(watermark)
        session.refresh(user_row)

        _sessions.revoke_all_for_user(session, user_id=user_row.id)

        token = _tokens.issue_token_pair(user_row)
        _set_auth_cookies(response, token, request)
        _sessions.record_session(
            session,
            user_id=user_row.id,
            refresh_token=token.refresh_token,
            user_agent=request.headers.get("user-agent"),
            ip_address=request.client.host if request.client else None,
            auth_method="password_change",
        )
        record_event(
            session=session,
            event_type="auth.password.changed",
            actor=user,
            target_type="user",
            target_id=str(user_row.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"forced": was_forced},
        )
        return AuthResponse(
            user_id=str(user_row.id),
            email=user_row.email,
            display_name=user_row.display_name,
            is_admin=user_row.is_admin,
            tenant_id=user_row.tenant_id,
            force_password_change=False,
        )


__all__ = ["change_password", "complete_password_setup", "router"]
