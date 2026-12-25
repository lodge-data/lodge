"""Login route for core authentication."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from backend.api.auth.dependencies import (
    AuthResponse,
    LoginRequest,
    _check_login_rate,
    _set_auth_cookies,
    get_auth_provider,
)
from backend.core.auth.base import AuthProvider
from backend.models.access.users import User

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/login", response_model=AuthResponse)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    auth: AuthProvider = Depends(get_auth_provider),
) -> AuthResponse:
    from backend.api.deps import get_session
    from backend.core.ops.audit_log import record_auth_failure, record_event

    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent")

    _check_login_rate(client_ip)
    token = await auth.authenticate(body.email, body.password)
    if token is None:
        logger.warning("Failed login attempt for email=%s from ip=%s", body.email, client_ip)
        with get_session() as session:
            record_auth_failure(
                session=session,
                event_type="login.failure",
                actor_email=body.email,
                reason="invalid_credentials",
                ip_address=client_ip,
                user_agent=user_agent,
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    # Decode user info from the initial token.
    user = await auth.validate_access_token(token.access_token)
    if user is None:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR)

    from backend.api.auth.memberships import resolve_session

    try:
        user = await resolve_session(user, request)
    except HTTPException as exc:
        raise HTTPException(
            403, "This account is not authorized to sign in to this organization."
        ) from exc
    with get_session() as session:
        record_event(
            session=session,
            event_type="login.success",
            actor=user,
            ip_address=client_ip,
            user_agent=user_agent,
        )

        # MFA gate. If the user has either confirmed TOTP
        # OR any registered passkey, do NOT issue auth cookies yet -
        # mint a short-lived challenge token and let the frontend
        # exchange it via /auth/mfa/verify (TOTP) or
        # /auth/webauthn/login/verify (passkey). The cookie is only
        # set after the second factor is proven.
        import backend.core.auth.totp as _totp
        import backend.core.auth.webauthn_passkey as _wa

        user_id_uuid = uuid.UUID(user.user_id)
        user_for_mfa = session.get(User, user_id_uuid)
        credential = _totp.get_credential(session, user_id=user_id_uuid)
        has_totp = user_for_mfa is not None and _totp.is_mfa_required_for(user_for_mfa, credential)
        has_passkey = user_for_mfa is not None and _wa.has_passkey(session, user_id=user_id_uuid)
        if user_for_mfa is not None and (has_totp or has_passkey):
            from backend.api.auth.mfa import issue_challenge_token_for

            challenge = issue_challenge_token_for(user_for_mfa)
            methods: list[str] = []
            if has_totp:
                methods.append("totp")
            if has_passkey:
                methods.append("webauthn")
            record_event(
                session=session,
                event_type="login.mfa_challenge_issued",
                actor=user,
                ip_address=client_ip,
                user_agent=user_agent,
            )
            return AuthResponse(
                user_id=user.user_id,
                email=user.email,
                display_name=user.display_name,
                is_admin=user.is_admin,
                tenant_id=user.tenant_id,
                force_password_change=bool(user_for_mfa.force_password_change),
                mfa_required=True,
                challenge_token=challenge,
                available_mfa_methods=methods,
            )

    _set_auth_cookies(response, token, request)

    # Persist the visible session row so /auth/me/sessions
    # shows this device. Falls under the same GDPR umbrella as the
    # audit log (lawful basis: account security).
    with get_session() as _sessions_session:
        import backend.core.auth.sessions as _sessions

        _sessions.record_session(
            _sessions_session,
            user_id=uuid.UUID(user.user_id),
            refresh_token=token.refresh_token,
            user_agent=user_agent,
            ip_address=client_ip,
            auth_method="password",
        )

        return AuthResponse(
            user_id=user.user_id,
            email=user.email,
            display_name=user.display_name,
            is_admin=user.is_admin,
            tenant_id=user.tenant_id,
            force_password_change=user.force_password_change,
        )


__all__ = ["login", "router"]
