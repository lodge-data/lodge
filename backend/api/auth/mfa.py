"""TOTP MFA endpoints for local-auth users.

POST /auth/mfa/setup    Start enrollment — returns secret + QR uri + recovery codes
POST /auth/mfa/confirm  Verify the first 6-digit code, stamp confirmed_at
GET  /auth/mfa/status   Read enrollment state (no secret/codes ever)
DELETE /auth/mfa        Disable MFA (requires current password + a valid TOTP/recovery code)
POST /auth/mfa/verify   Login MFA challenge: trade an mfa_challenge_token for auth cookies

The login flow is changed by ``backend/api/auth/__init__.py::login`` to NOT
set auth cookies when the user has a confirmed credential. Instead
it returns ``{"mfa_required": true, "challenge_token": "..."}`` and
the frontend submits the code to /auth/mfa/verify.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any, Optional

import segno
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

import backend.core.auth.tokens as tokens
import backend.core.auth.totp as totp
from backend.api.auth import _check_login_rate, _set_auth_cookies, get_current_user
from backend.api.deps import get_session
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.auth.local import verify_password
from backend.core.ops.audit_log import record_auth_failure, record_event
from backend.models.access.mfa import MfaSetupResponse, MfaStatusResponse
from backend.models.access.users import User

router = APIRouter(prefix="/auth/mfa", tags=["auth"])


_MFA_CHALLENGE_TTL = timedelta(minutes=5)
_MFA_CHALLENGE_TOKEN_TYPE = "mfa_challenge"


def _issue_challenge_token(user: User) -> str:
    """Short-lived JWT carrying just the user_id and an mfa marker.

    The token sets BOTH ``token_type=mfa_challenge`` and
    ``type=mfa_challenge``. The access-token validator at
    ``backend/core/auth/tokens.py`` checks ``type == "access"`` and
    rejects everything else, which is what keeps a stolen challenge
    from being used as a session token. The ``token_type`` claim is
    the historical name used internally by ``_decode_challenge_token``.
    """
    return tokens.create_auth_token(
        {
            "sub": str(user.id),
            "token_type": _MFA_CHALLENGE_TOKEN_TYPE,
            "type": _MFA_CHALLENGE_TOKEN_TYPE,
        },
        _MFA_CHALLENGE_TTL,
    )


async def _decode_challenge_token(raw: str) -> Optional[uuid.UUID]:
    """Decode the challenge JWT and confirm it isn't already burned.

    Single-use semantics: ``/auth/mfa/verify`` adds the raw token to
    the Redis revocation blocklist on success. Subsequent presentation
    of the same token is rejected here so a captured challenge can't
    be replayed within its 5-min TTL. Same fail-closed posture as
    access-token validation.
    """
    payload = tokens.decode_auth_token(raw)
    if not payload or payload.get("token_type") != _MFA_CHALLENGE_TOKEN_TYPE:
        return None
    if await tokens.is_revoked(raw):
        return None
    sub = payload.get("sub")
    if not sub:
        return None
    try:
        return uuid.UUID(str(sub))
    except (ValueError, TypeError):
        return None


async def _require_authed_user(
    auth_user: AuthUser = Depends(get_current_user),
) -> User:
    """Resolve the User row for the calling AuthUser. Used by the
    setup/confirm/disable/status endpoints; the verify endpoint uses
    the challenge-token path instead.
    """
    with get_session() as session:
        user = session.get(User, uuid.UUID(auth_user.user_id))
        if user is None or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found",
            )
        return user


# ---------------------------------------------------------------------------
# Setup / confirm / status / disable
# ---------------------------------------------------------------------------


@router.post("/setup", response_model=MfaSetupResponse)
def setup_mfa(user: User = Depends(_require_authed_user)) -> MfaSetupResponse:
    """Start (or restart) MFA enrollment for the calling user.

    Returns the plaintext secret + provisioning URI + plaintext
    recovery codes — these are shown to the user **once** and never
    again. Subsequent GET /auth/mfa/status returns only the count
    of remaining recovery codes.

    Raises 409 if the user already has a CONFIRMED credential —
    operator must DELETE /auth/mfa first.
    """
    with get_session() as session:
        try:
            _, secret, codes = totp.start_enrollment(session, user=user)
        except totp.AlreadyEnrolledError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    issuer = (settings.frontend_url or "Lodge").replace("https://", "").replace(
        "http://", ""
    ) or "Lodge"
    uri = totp.provisioning_uri(secret=secret, account_email=user.email, issuer=issuer)
    qr_svg_data_url = segno.make(uri, error="m").svg_data_uri(scale=5, border=2)
    return MfaSetupResponse(
        secret=secret,
        provisioning_uri=uri,
        qr_svg_data_url=qr_svg_data_url,
        recovery_codes=codes,
    )


class _ConfirmBody(BaseModel):
    code: str = Field(min_length=4, max_length=12)


@router.post("/confirm", status_code=status.HTTP_204_NO_CONTENT)
def confirm_mfa(
    body: _ConfirmBody,
    request: Request,
    user: User = Depends(_require_authed_user),
) -> Response:
    client_ip = request.client.host if request.client else "unknown"
    # Rate-limit even though the endpoint is auth-required — an
    # attacker who has a stolen cookie shouldn't be able to brute-
    # force the 6-digit space during the first-confirmation window.
    _check_login_rate(client_ip)
    with get_session() as session:
        ok = totp.confirm_enrollment(session, user=user, code=body.code)
        if not ok:
            record_auth_failure(
                session=session,
                event_type="mfa.confirm.failure",
                actor_email=user.email,
                reason="invalid_code",
                ip_address=client_ip,
                user_agent=request.headers.get("user-agent"),
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Invalid code. Make sure your authenticator clock is in sync, then try again."
                ),
            )
        record_event(
            session=session,
            event_type="mfa.enrolled",
            actor_email=user.email,
            target_type="user",
            target_id=str(user.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/status", response_model=MfaStatusResponse)
def status_mfa(user: User = Depends(_require_authed_user)) -> MfaStatusResponse:
    with get_session() as session:
        cred = totp.get_credential(session, user_id=user.id)
        if cred is None:
            return MfaStatusResponse(enrolled=False, confirmed=False)
        return MfaStatusResponse(
            enrolled=True,
            confirmed=cred.confirmed_at is not None,
            last_used_at=cred.last_used_at,
            recovery_codes_remaining=len(cred.recovery_codes_hashed),
        )


class _DisableBody(BaseModel):
    password: str = Field(min_length=1, max_length=256)
    code: str = Field(min_length=4, max_length=12)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def disable_mfa(
    body: _DisableBody,
    request: Request,
    user: User = Depends(_require_authed_user),
) -> Response:
    """Disable MFA. Rate-limited like /auth/login so a stolen-cookie
    attacker can't brute-force the disarm path. Requires both:

    - the user's current password (to defend against a stolen
      cookie / open browser)
    - a valid current TOTP code OR an unused recovery code (so a
      stolen-cookie attacker without the device can't disarm MFA)

    Both checks emit ``auth.failure`` audit rows on miss so a brute
    force attempt shows up in the dashboard.
    """
    client_ip = request.client.host if request.client else "unknown"
    _check_login_rate(client_ip)
    if not user.hashed_password or not verify_password(body.password, user.hashed_password):
        with get_session() as session:
            record_auth_failure(
                session=session,
                event_type="mfa.disable.failure",
                actor_email=user.email,
                reason="invalid_password",
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Current password is incorrect.",
        )
    with get_session() as session:
        if not totp.verify_login_code(session, user=user, code=body.code):
            record_auth_failure(
                session=session,
                event_type="mfa.disable.failure",
                actor_email=user.email,
                reason="invalid_code",
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid TOTP or recovery code.",
            )
        totp.disable(session, user=user)
        record_event(
            session=session,
            event_type="mfa.disabled",
            actor_email=user.email,
            target_type="user",
            target_id=str(user.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Login challenge step
# ---------------------------------------------------------------------------


class _VerifyBody(BaseModel):
    challenge_token: str
    code: str = Field(min_length=4, max_length=12)


class _VerifyResponse(BaseModel):
    user_id: str
    email: str
    display_name: str
    is_admin: bool
    tenant_id: uuid.UUID | None = None
    force_password_change: bool = False


def issue_challenge_token_for(user: User) -> str:
    """Public helper for ``backend/api/auth/__init__.py::login`` so it can mint
    the challenge token without re-importing private symbols.
    """
    return _issue_challenge_token(user)


@router.post("/verify", response_model=_VerifyResponse)
async def verify_login_mfa(
    body: _VerifyBody,
    request: Request,
    response: Response,
) -> _VerifyResponse:
    """Trade a 6-digit TOTP code (or single-use recovery code) plus
    the challenge token for a full auth cookie pair.

    Wrong code -> 401 + audit row. Expired/invalid challenge token
    -> 401 + a different audit reason so the dashboard can tell
    "user fumbled the code" from "stale challenge".

    Rate-limited per IP via the same gate that protects /auth/login
    so an attacker can't brute-force the 6-digit TOTP space; on
    success the challenge token is added to the Redis revocation
    blocklist so a captured challenge can't be replayed within its
    5-minute TTL.
    """
    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent")
    _check_login_rate(client_ip)

    user_id = await _decode_challenge_token(body.challenge_token)
    if user_id is None:
        with get_session() as session:
            record_auth_failure(
                session=session,
                event_type="mfa.verify.failure",
                actor_email="unknown",
                reason="invalid_challenge_token",
                ip_address=client_ip,
                user_agent=user_agent,
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="MFA challenge expired. Sign in again.",
        )
    with get_session() as session:
        user = session.get(User, user_id)
        if user is None or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="MFA challenge expired. Sign in again.",
            )
        if not totp.verify_login_code(session, user=user, code=body.code):
            record_auth_failure(
                session=session,
                event_type="mfa.verify.failure",
                actor_email=user.email,
                reason="invalid_code",
                ip_address=client_ip,
                user_agent=user_agent,
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid TOTP or recovery code.",
            )
        token = tokens.issue_token_pair(user)
        verified_user_id = user.id
        verify_response = _VerifyResponse(
            user_id=str(user.id),
            email=user.email,
            display_name=user.display_name,
            is_admin=user.is_admin,
            tenant_id=user.tenant_id,
            force_password_change=bool(user.force_password_change),
        )
        record_event(
            session=session,
            event_type="login.mfa_success",
            actor_email=verify_response.email,
            target_type="user",
            target_id=verify_response.user_id,
            ip_address=client_ip,
            user_agent=user_agent,
        )
    # Burn the challenge so a captured (token, code) pair can't be
    # replayed for a second cookie pair within the 5-min TTL.
    await tokens.revoke_token(
        body.challenge_token, ttl_seconds=int(_MFA_CHALLENGE_TTL.total_seconds())
    )
    _set_auth_cookies(response, token, request)
    # Persist the visible session row.
    with get_session() as _sess_db:
        import backend.core.auth.sessions as _sessions

        _sessions.record_session(
            _sess_db,
            user_id=verified_user_id,
            refresh_token=token.refresh_token,
            user_agent=user_agent,
            ip_address=client_ip,
            auth_method="totp",
        )
    return verify_response


__all__: list[Any] = ["router", "issue_challenge_token_for"]
