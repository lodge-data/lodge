import asyncio
import logging
import time
import uuid
from collections import defaultdict
from typing import Literal, Optional, cast

from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from backend.api.auth.api_key_access import enforce_api_key_operation_boundary
from backend.api.auth.api_key_principal import _resolve_api_key_user
from backend.config import settings
from backend.core.auth.api_key_origin import add_api_key_origin
from backend.core.auth.base import AuthProvider, AuthToken, AuthUser
from backend.core.auth.system_admin import is_system_admin_request, is_system_admin_user
from backend.core.middleware.library_context import set_request_personal_default
from backend.core.middleware.principal_context import set_request_principal
from backend.core.middleware.tenant_context import (
    HEADER_NAME,
    parse_tenant_header,
    set_request_tenant_id,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Simple in-memory rate limiter for login (per IP, 10 attempts / 60 seconds)
# ---------------------------------------------------------------------------
_LOGIN_RATE_WINDOW = 60  # seconds
_LOGIN_RATE_MAX = 10

_login_attempts: dict[str, list[float]] = defaultdict(list)


def _check_login_rate(ip: str) -> None:
    now = time.monotonic()
    timestamps = _login_attempts[ip]
    _login_attempts[ip] = [t for t in timestamps if now - t < _LOGIN_RATE_WINDOW]
    if len(_login_attempts[ip]) >= _LOGIN_RATE_MAX:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Try again later.",
        )
    _login_attempts[ip].append(now)


security = HTTPBearer(auto_error=False)

_auth_provider: AuthProvider | None = None


def set_auth_provider(provider: AuthProvider) -> None:
    global _auth_provider
    _auth_provider = provider


def get_auth_provider() -> AuthProvider:
    if _auth_provider is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Auth provider not initialized",
        )
    return _auth_provider


def _auth_cookie_domain(request: Request) -> Optional[str]:
    """``LODGE_COOKIE_DOMAIN`` when the browser's host lies inside it, else host-only.

    A browser rejects a cookie whose Domain does not cover the responding host,
    so a deployment domain applied on a tenant's custom domain would make every
    sign-in silently fail. Custom domains always get host-only cookies, which
    also keeps a session from leaking to sibling hosts the tenant controls.
    """
    from backend.core.enterprise_hooks import request_host

    configured = settings.cookie_domain.strip().lstrip(".").lower()
    if not configured:
        return None
    host = (request_host(request) or "").lower()
    hostname = host.rsplit(":", 1)[0] if not host.startswith("[") else host
    if hostname == configured or hostname.endswith(f".{configured}"):
        return settings.cookie_domain
    return None


def _set_auth_cookies(response: Response, token: AuthToken, request: Request) -> None:
    """Set httpOnly cookies for access and refresh tokens."""
    samesite = cast(Literal["lax", "strict", "none"], settings.cookie_samesite)
    domain = _auth_cookie_domain(request)

    response.set_cookie(
        key="access_token",
        value=token.access_token,
        max_age=settings.access_token_expire_minutes * 60,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=samesite,
        path="/",
        domain=domain,
    )
    response.set_cookie(
        key="refresh_token",
        value=token.refresh_token,
        max_age=settings.refresh_token_expire_days * 86400,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=samesite,
        path="/",
        domain=domain,
    )


def _clear_auth_cookies(response: Response, request: Request) -> None:
    """Remove auth cookies, on the same Domain they were set with."""
    domain = _auth_cookie_domain(request)
    response.delete_cookie("access_token", path="/", domain=domain)
    response.delete_cookie("refresh_token", path="/", domain=domain)


class LoginRequest(BaseModel):
    email: str
    password: str


class PasswordSetupRequest(BaseModel):
    token: str
    password: str


class PasswordSetupResponse(BaseModel):
    email: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


def _request_tenant_id(user: AuthUser, request: Request) -> uuid.UUID | None:
    """Human memberships are already resolved. Only operators can override scope here."""
    header_tenant_id = parse_tenant_header(request.headers.get(HEADER_NAME))
    if user.is_admin and user.tenant_id is None and header_tenant_id is not None:
        return header_tenant_id
    return user.tenant_id or user.key_default_tenant_id


_FORCE_PASSWORD_CHANGE_ALLOWED_PATHS = {
    "/api/auth/me",
    "/api/auth/logout",
    "/api/auth/change-password",
    "/auth/me",
    "/auth/logout",
    "/auth/change-password",
}


def _enforce_password_change_gate(user: AuthUser, request: Request) -> None:
    if user.principal_kind != "user" or not user.force_password_change:
        return
    if request.url.path in _FORCE_PASSWORD_CHANGE_ALLOWED_PATHS:
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Password change required",
    )


_ADMIN_MFA_ENROLLMENT_ALLOWED_PREFIXES = (
    "/api/auth/mfa",
    "/api/auth/webauthn",
    "/auth/mfa",
    "/auth/webauthn",
)


def _enforce_admin_mfa_gate(user: AuthUser, request: Request) -> None:
    if not settings.admin_require_mfa:
        return
    if user.principal_kind != "user" or not user.is_admin:
        return
    path = request.url.path
    if path in _FORCE_PASSWORD_CHANGE_ALLOWED_PATHS or any(
        path == prefix or path.startswith(f"{prefix}/")
        for prefix in _ADMIN_MFA_ENROLLMENT_ALLOWED_PREFIXES
    ):
        return

    import backend.core.auth.totp as _totp
    import backend.core.auth.webauthn_passkey as _wa
    from backend.api.deps import get_session
    from backend.models.access.users import User

    try:
        user_id = uuid.UUID(user.user_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator MFA enrollment required",
        ) from exc

    with get_session() as session:
        user_row = session.get(User, user_id)
        if user_row is None or user_row.auth_provider != "local":
            return
        credential = _totp.get_credential(session, user_id=user_id)
        has_totp = _totp.is_mfa_required_for(user_row, credential)
        has_passkey = _wa.has_passkey(session, user_id=user_id)
    if not (has_totp or has_passkey):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator MFA enrollment required",
        )


HOST_TENANT_MISMATCH_DETAIL = "This session belongs to a different organization. Sign in again."


def outside_host_tenant(tenant_id: object, host_tenant_id: uuid.UUID) -> bool:
    """Whether a principal of ``tenant_id`` may not act on that tenant's custom domain.

    On a verified custom domain only that tenant's own principals are admitted.
    This is what makes a session minted elsewhere (another tenant's domain, the
    Lodge host, a cookie planted from a sibling subdomain the tenant does not
    control, an API key) useless there; the sign-in gate alone cannot, because
    it runs only when a password is entered on the domain. Deployment
    administrators have no home tenant and are refused too: they use the Lodge
    host. Lodge hosts are not gated.
    """
    return tenant_id is None or uuid.UUID(str(tenant_id)) != host_tenant_id


async def _enforce_host_tenant(user: AuthUser, request: Request) -> None:
    from backend.core.enterprise_hooks import resolve_request_host_tenant_async

    host_tenant = await resolve_request_host_tenant_async(request)
    if host_tenant is not None and outside_host_tenant(user.tenant_id, host_tenant.tenant_id):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=HOST_TENANT_MISMATCH_DETAIL,
            headers={"WWW-Authenticate": "Bearer"},
        )


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    auth: AuthProvider = Depends(get_auth_provider),
) -> AuthUser:
    # Try Bearer header first, then cookie
    token = None
    if credentials:
        token = credentials.credentials
    else:
        token = request.cookies.get("access_token")

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Tokens starting with ``exk_`` are personal API keys.
    # Resolve via the api_keys table + load the user row. JWT path
    # (AuthProvider) handles everything else — the prefix check
    # short-circuits before JWT validation so a plaintext API key
    # never gets interpreted as a malformed JWT and logs confusing
    # "JWT signature invalid" errors.
    if token.startswith("exk_"):
        # Cap the token length at 256 before hashing. A real key
        # is 52 chars; anything over 256 is a malformed/hostile
        # input trying to waste SHA-256 work + a DB lookup. 401
        # (same as any bad key) so the endpoint doesn't leak
        # "your token was rejected for being too long".
        if len(token) > 256:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or revoked API key",
                headers={"WWW-Authenticate": "Bearer"},
            )
        resolved = await _resolve_api_key_user(token)
        if resolved is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or revoked API key",
                headers={"WWW-Authenticate": "Bearer"},
            )
        api_key_user, key_id, limit, key_concurrency = resolved
        # Per-key rate limit enforcement. ``limit`` is
        # None for keys without a configured cap — the enforcer
        # short-circuits in that case (no Redis round-trip), so
        # the zero-config path stays free. Fails open on Redis
        # outage per the enforcer's contract.
        #
        # ``check_rate_limit`` uses the synchronous redis-py
        # client, so running it directly inside this async
        # dependency would stall the event loop for the round-
        # trip. Hand the sync call off to the default thread
        # pool via asyncio.to_thread. Short-circuit the thread
        # hop entirely when no limit is configured to keep the
        # zero-config path free of even the thread-dispatch cost.
        from backend.modules.api_keys.rate_limit import (
            RateLimitCheck,
            check_rate_limit,
        )

        if limit is None:
            decision = RateLimitCheck(admitted=True, limit=0, remaining=0, retry_after=0)
        else:
            decision = await asyncio.to_thread(check_rate_limit, key_id, limit)
        if not decision.admitted:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    f"API key rate limit exceeded "
                    f"({decision.limit} req/min). Retry in "
                    f"{decision.retry_after}s."
                ),
                headers={
                    "Retry-After": str(decision.retry_after),
                    "X-RateLimit-Limit": str(decision.limit),
                    "X-RateLimit-Remaining": "0",
                },
            )
        await _enforce_host_tenant(api_key_user, request)
        enforce_api_key_operation_boundary(api_key_user, request)
        set_request_tenant_id(request, _request_tenant_id(api_key_user, request))
        set_request_principal(
            api_key_user.principal_kind,
            api_key_user.user_id,
            system_admin=is_system_admin_user(api_key_user),
        )
        if api_key_user.principal_kind == "user":
            set_request_personal_default()
        # Rows this request creates or changes that start agent work record the
        # key, so work that outlives the request keeps the key's merge limit.
        add_api_key_origin((key_id,))
        from backend.core.middleware.resource_metering import (
            admit_request,
            api_key_lanes,
        )

        # The key's requests take slots from the key's own lane, not from the
        # tenant's request ceiling; the tenant's allowances still count them.
        await admit_request(request, lanes=api_key_lanes(key_id, key_concurrency))
        _enforce_password_change_gate(api_key_user, request)
        _enforce_admin_mfa_gate(api_key_user, request)
        from backend.core.auth.request_identity import stamp_verified_http_caller

        stamp_verified_http_caller(api_key_user)
        from backend.modules.permissions.view_as.guard import refuse_credential

        # Keys never view as someone; asking to is refused, not ignored.
        refuse_credential(request)
        return api_key_user

    user = await auth.validate_access_token(token)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    from backend.api.auth.memberships import resolve_session

    user = await resolve_session(user, request)
    set_request_tenant_id(request, _request_tenant_id(user, request))
    set_request_principal(
        user.principal_kind, user.user_id, system_admin=is_system_admin_user(user)
    )
    if user.principal_kind == "user":
        set_request_personal_default()
    from backend.core.middleware.resource_metering import admit_request

    await admit_request(request)
    _enforce_password_change_gate(user, request)
    _enforce_admin_mfa_gate(user, request)
    from backend.core.auth.request_identity import stamp_verified_http_caller

    stamp_verified_http_caller(user)
    from backend.modules.permissions.view_as.guard import enter_from_request

    # An administrator viewing a project as someone else runs as that person.
    return await enter_from_request(request, user)


async def require_admin(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required",
        )
    return user


# The system-admin boundary itself lives in backend/core/auth/system_admin.py so the
# project authorization resolver can share it: backend/core may not import
# backend/api. Imported here under its own name because this is the import path
# every route already uses, so there is still exactly one definition.


async def require_system_admin(user: AuthUser = Depends(require_admin)) -> AuthUser:
    """Require a cross-tenant system-admin request.

    Tenant-scoped admins are valid project operators, but they must not
    enter global operational surfaces that intentionally aggregate all
    tenants. System-admin mode is represented by an admin principal with
    no active tenant context.
    """
    if not is_system_admin_request(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="System admin privileges required",
        )
    return user


class AuthResponse(BaseModel):
    user_id: str
    email: str
    display_name: str
    is_admin: bool
    tenant_id: Optional[uuid.UUID] = None
    force_password_change: bool = False
    # When the user has confirmed TOTP MFA, login returns 200
    # with ``mfa_required=true`` and a short-lived ``challenge_token``
    # instead of setting auth cookies. The frontend then submits the
    # 6-digit code (or a recovery code) to ``/auth/mfa/verify`` to
    # exchange the challenge for the actual cookie pair. Both fields
    # are absent on the no-MFA path so callers that haven't been
    # updated continue to work unchanged.
    mfa_required: bool = False
    challenge_token: Optional[str] = None
    # Which methods the user can satisfy the challenge with.
    # ``totp`` when a confirmed TOTP credential exists; ``webauthn``
    # when at least one passkey is registered. Both can be true; the
    # frontend lets the user pick. Empty list means no MFA required.
    available_mfa_methods: list[str] = []
