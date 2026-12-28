"""WebAuthn / passkey endpoints.

POST /auth/webauthn/register/options    Begin enrollment (auth required)
POST /auth/webauthn/register/verify     Finish enrollment, store credential
GET  /auth/webauthn/credentials         List the calling user's passkeys
DELETE /auth/webauthn/credentials/{id}  Remove a passkey
POST /auth/webauthn/login/options       Begin assertion (challenge token from /auth/login)
POST /auth/webauthn/login/verify        Finish assertion, set auth cookies

The login flow is the same shape as TOTP MFA: /auth/login
returns ``mfa_required + challenge_token + available_methods`` when
the user has either a TOTP credential or any passkey, and the
frontend picks one.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

import backend.core.auth.tokens as tokens
import backend.core.auth.webauthn_passkey as wa
from backend.api.auth import _check_login_rate, _set_auth_cookies, get_current_user
from backend.api.deps import get_session
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.enterprise_hooks import request_public_origin_async
from backend.core.ops.audit_log import record_auth_failure, record_event
from backend.models.access.users import User
from backend.models.access.webauthn import WebauthnCredentialRead

router = APIRouter(prefix="/auth/webauthn", tags=["auth"])


async def _origin_from_request(request: Request) -> str:
    """Browser origin for a WebAuthn ceremony; the RP id derives from it.

    A verified tenant custom domain is its own relying party, so passkeys
    registered there work there (and those registered on the Lodge host do
    not, by WebAuthn's design). Otherwise the configured ``frontend_url``
    wins; the request's Origin header is the development fallback.
    """
    public_origin = await request_public_origin_async(request)
    if public_origin:
        return public_origin
    origin = request.headers.get("origin")
    if origin:
        return origin
    # Last-ditch fallback: scheme + host. Not strictly correct (no port)
    # but better than failing to register.
    return f"{request.url.scheme}://{request.headers.get('host', 'localhost')}"


def _rp_name() -> str:
    return settings.frontend_url or "Lodge"


async def _require_authed_user(
    auth_user: AuthUser = Depends(get_current_user),
) -> User:
    with get_session() as session:
        user = session.get(User, uuid.UUID(auth_user.user_id))
        if user is None or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found",
            )
        return user


# ---------------------------------------------------------------------------
# Registration (authed)
# ---------------------------------------------------------------------------


class _RegisterOptionsResponse(BaseModel):
    options: dict[str, Any]
    challenge_token: str


@router.post("/register/options", response_model=_RegisterOptionsResponse)
async def register_options(
    request: Request, user: User = Depends(_require_authed_user)
) -> _RegisterOptionsResponse:
    with get_session() as session:
        existing = wa.get_credentials_for_user(session, user_id=user.id)
        options, token = wa.start_registration(
            user=user,
            rp_name=_rp_name(),
            origin=await _origin_from_request(request),
            existing_credentials=existing,
        )
    return _RegisterOptionsResponse(options=options, challenge_token=token)


class _RegisterVerifyBody(BaseModel):
    challenge_token: str
    friendly_name: str = Field(min_length=1, max_length=128)
    response: dict[str, Any]


@router.post(
    "/register/verify",
    response_model=WebauthnCredentialRead,
    status_code=status.HTTP_201_CREATED,
)
def register_verify(
    body: _RegisterVerifyBody,
    request: Request,
    user: User = Depends(_require_authed_user),
) -> WebauthnCredentialRead:
    client_ip = request.client.host if request.client else "unknown"
    _check_login_rate(client_ip)
    with get_session() as session:
        try:
            cred = wa.verify_registration(
                session,
                user=user,
                challenge_token=body.challenge_token,
                response=body.response,
                friendly_name=body.friendly_name,
            )
        except wa.ChallengeMismatchError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except Exception as exc:
            record_auth_failure(
                session=session,
                event_type="webauthn.register.failure",
                actor_email=user.email,
                reason=type(exc).__name__,
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Passkey verification failed.",
            ) from exc
        record_event(
            session=session,
            event_type="webauthn.registered",
            actor_email=user.email,
            target_type="user",
            target_id=str(user.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "credential_id": cred.credential_id,
                "friendly_name": cred.friendly_name,
                "aaguid": cred.aaguid,
            },
        )
        return WebauthnCredentialRead.model_validate(cred)


@router.get("/credentials", response_model=list[WebauthnCredentialRead])
def list_credentials(
    user: User = Depends(_require_authed_user),
) -> list[WebauthnCredentialRead]:
    with get_session() as session:
        rows = wa.get_credentials_for_user(session, user_id=user.id)
        return [WebauthnCredentialRead.model_validate(r) for r in rows]


@router.delete("/credentials/{credential_row_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_credential_endpoint(
    credential_row_id: uuid.UUID,
    request: Request,
    user: User = Depends(_require_authed_user),
) -> Response:
    with get_session() as session:
        ok = wa.delete_credential(session, user=user, credential_row_id=credential_row_id)
        if not ok:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Passkey not found.",
            )
        record_event(
            session=session,
            event_type="webauthn.deleted",
            actor_email=user.email,
            target_type="user",
            target_id=str(user.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"credential_row_id": str(credential_row_id)},
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Login (challenge-token authed)
# ---------------------------------------------------------------------------


class _LoginOptionsBody(BaseModel):
    # The mfa_challenge_token from POST /auth/login (carries the
    # user_id under the same blocklist as the TOTP path).
    challenge_token: str


class _LoginOptionsResponse(BaseModel):
    options: dict[str, Any]
    webauthn_challenge_token: str


@router.post("/login/options", response_model=_LoginOptionsResponse)
async def login_options(body: _LoginOptionsBody, request: Request) -> _LoginOptionsResponse:
    """Trade a still-valid mfa_challenge_token (from /auth/login) for
    a fresh WebAuthn assertion challenge. The mfa challenge token is
    NOT consumed here — a captured one is invalidated only on a
    successful verify (login or webauthn).
    """
    from backend.api.auth.mfa import _MFA_CHALLENGE_TOKEN_TYPE

    payload = tokens.decode_auth_token(body.challenge_token)
    if not payload or payload.get("token_type") != _MFA_CHALLENGE_TOKEN_TYPE:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="MFA challenge expired. Sign in again.",
        )
    if await tokens.is_revoked(body.challenge_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="MFA challenge already used.",
        )
    sub = payload.get("sub")
    if not sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="MFA challenge expired. Sign in again.",
        )
    try:
        user_id = uuid.UUID(str(sub))
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="MFA challenge expired. Sign in again.",
        ) from exc

    with get_session() as session:
        if not wa.has_passkey(session, user_id=user_id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No passkeys registered for this account.",
            )
        options, webauthn_token = wa.start_authentication(
            session, user_id=user_id, origin=await _origin_from_request(request)
        )
    return _LoginOptionsResponse(options=options, webauthn_challenge_token=webauthn_token)


class _LoginVerifyBody(BaseModel):
    mfa_challenge_token: str
    webauthn_challenge_token: str
    response: dict[str, Any]


class _LoginVerifyResponse(BaseModel):
    user_id: str
    email: str
    display_name: str
    is_admin: bool
    tenant_id: uuid.UUID | None = None
    force_password_change: bool = False


@router.post("/login/verify", response_model=_LoginVerifyResponse)
async def login_verify(
    body: _LoginVerifyBody, request: Request, response: Response
) -> _LoginVerifyResponse:
    """Verify the WebAuthn assertion and trade BOTH challenge tokens
    (the outer mfa_challenge from /auth/login plus the inner webauthn
    challenge from /auth/webauthn/login/options) for the auth cookie
    pair. Same single-use semantics as the TOTP path: both tokens
    are added to the revocation blocklist on success.
    """
    from backend.api.auth.mfa import _MFA_CHALLENGE_TOKEN_TYPE

    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent")
    _check_login_rate(client_ip)

    # Outer mfa_challenge_token must still be valid.
    outer = tokens.decode_auth_token(body.mfa_challenge_token)
    if not outer or outer.get("token_type") != _MFA_CHALLENGE_TOKEN_TYPE:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="MFA challenge expired. Sign in again.",
        )
    if await tokens.is_revoked(body.mfa_challenge_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="MFA challenge already used.",
        )
    sub = outer.get("sub")
    if not sub:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid")
    user_id = uuid.UUID(str(sub))

    with get_session() as session:
        verified_user_id = wa.verify_authentication(
            session,
            challenge_token=body.webauthn_challenge_token,
            response=body.response,
        )
        if verified_user_id is None or verified_user_id != user_id:
            record_auth_failure(
                session=session,
                event_type="webauthn.verify.failure",
                actor_email="unknown",
                reason="invalid_assertion",
                ip_address=client_ip,
                user_agent=user_agent,
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Passkey verification failed.",
            )
        user = session.get(User, user_id)
        if user is None or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found.",
            )
        token = tokens.issue_token_pair(user)
        verified_uid = user.id
        verify_response = _LoginVerifyResponse(
            user_id=str(user.id),
            email=user.email,
            display_name=user.display_name,
            is_admin=user.is_admin,
            tenant_id=user.tenant_id,
            force_password_change=bool(user.force_password_change),
        )
        record_event(
            session=session,
            event_type="login.webauthn_success",
            actor_email=verify_response.email,
            target_type="user",
            target_id=verify_response.user_id,
            ip_address=client_ip,
            user_agent=user_agent,
        )
    # Burn both tokens so neither can be replayed within their TTL.
    await tokens.revoke_token(body.mfa_challenge_token, ttl_seconds=int((60 * 5)))
    await tokens.revoke_token(body.webauthn_challenge_token, ttl_seconds=60)

    _set_auth_cookies(response, token, request)
    # Persist the visible session row.
    with get_session() as _sess_db:
        import backend.core.auth.sessions as _sessions

        _sessions.record_session(
            _sess_db,
            user_id=verified_uid,
            refresh_token=token.refresh_token,
            user_agent=user_agent,
            ip_address=client_ip,
            auth_method="webauthn",
        )
    return verify_response


__all__ = ["router"]
