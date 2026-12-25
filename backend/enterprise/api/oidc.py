"""
OIDC authentication endpoints.

GET /auth/oidc/authorize  -- redirect to IdP
GET /auth/oidc/callback   -- handle IdP callback, set cookies, redirect to frontend
GET /auth/oidc/config     -- public endpoint returning OIDC status for the login page

Per-tenant OIDC override:
  If the incoming request resolves to a tenant via the Host header
  and that tenant has a TenantOidcConfig row, the per-tenant IdP is
  used instead of the global OIDC settings.  The tenant_id is stored
  in the session during authorize so the callback can retrieve the
  correct client config.
"""

import asyncio
import logging
import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse

from backend.api.connectors.oauth_responses import _is_safe_relative_path
from backend.config import settings
from backend.core.auth.google.signin import google_signin_enabled
from backend.core.auth.microsoft.signin import microsoft_signin_enabled
from backend.enterprise.entitlements import SSO_DISABLED_DETAIL, sso_entitled
from backend.enterprise.tenants.request_host import resolve_request_host_tenant_async
from backend.modules.billing.plan_features import tenant_plan_includes

router = APIRouter(prefix="/auth/oidc", tags=["oidc"])

logger = logging.getLogger(__name__)

_oidc_provider = None


def set_oidc_provider(provider) -> None:
    global _oidc_provider
    _oidc_provider = provider


def _get_oidc_provider():
    if _oidc_provider is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="OIDC not configured",
        )
    return _oidc_provider


def _require_sso_entitlement() -> None:
    if not sso_entitled(settings):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=SSO_DISABLED_DETAIL,
        )


def _tenant_oidc_config(tenant_id: uuid.UUID):
    """The organization's own IdP, or None when it has none or its plan lacks SSO.

    A plan without SSO keeps the saved configuration (a downgrade deletes
    nothing) but never signs anyone in through it.
    """
    from backend.api.deps import get_session
    from backend.enterprise.tenants.oidc_service import get_config

    with get_session() as session:
        if not tenant_plan_includes(session, tenant_id, "sso"):
            return None
        return get_config(session, tenant_id=tenant_id)


async def _resolve_tenant_from_request(request: Request):
    """Return the (HostTenant, TenantOidcConfig | None) pair for the
    request's verified custom domain, or (None, None) on a Lodge host.
    Database reads run off the event loop.
    """
    host_tenant = await resolve_request_host_tenant_async(request)
    if host_tenant is None:
        return None, None
    return host_tenant, await asyncio.to_thread(_tenant_oidc_config, host_tenant.tenant_id)


def _custom_domain_callback_uri(host_tenant) -> str:
    """The callback on the custom domain itself.

    The session cookie must be set by a response from the host the user
    signed in on, so a tenant's IdP redirects back to that host. The tenant
    registers this URI with its IdP.
    """
    return f"{host_tenant.origin}/api/auth/oidc/callback"


@router.get("/config")
async def oidc_config(request: Request) -> dict:
    """Public endpoint: which sign-in buttons the login page shows.

    On a tenant's custom domain only that tenant's own IdP is offered: the
    deployment IdP redirects to the Lodge host, so its session would never
    reach the custom domain. On a Lodge host the global settings apply.
    Sign in with Microsoft and Sign in with Google are offered on Lodge hosts
    whenever they are set up, independent of the SSO entitlement: they are
    personal sign-in methods, not an organization's identity provider.
    """
    if not sso_entitled(settings):
        host_tenant = await resolve_request_host_tenant_async(request)
        return {
            "oidc_enabled": False,
            "provider_name": None,
            "microsoft_enabled": host_tenant is None and microsoft_signin_enabled(),
            "google_enabled": host_tenant is None and google_signin_enabled(),
        }
    host_tenant, config = await _resolve_tenant_from_request(request)
    if config is not None and config.enabled:
        oidc_enabled, provider_name = True, config.provider_name
    elif host_tenant is not None:
        oidc_enabled, provider_name = False, None
    else:
        oidc_enabled = settings.oidc_enabled
        provider_name = "SSO" if oidc_enabled else None
    return {
        "oidc_enabled": oidc_enabled,
        "provider_name": provider_name,
        "microsoft_enabled": host_tenant is None and microsoft_signin_enabled(),
        "google_enabled": host_tenant is None and google_signin_enabled(),
    }


@router.get("/authorize")
async def oidc_authorize(request: Request):
    """Redirect to the OIDC identity provider for authentication.

    Uses per-tenant config when available; falls back to the global OIDC
    provider on a Lodge host only. Stores tenant_id in the session so the
    callback can retrieve the right config after the IdP redirects back.
    """
    _require_sso_entitlement()
    next_path = request.query_params.get("next", "/")
    if not _is_safe_relative_path(next_path):
        raise HTTPException(status_code=400, detail="Invalid return path")
    request.session["_oidc_next"] = next_path
    host_tenant, config = await _resolve_tenant_from_request(request)

    if config is not None and config.enabled:
        from backend.enterprise.tenants.oidc_service import get_tenant_oauth

        provider = _get_oidc_provider()
        tenant_oauth = get_tenant_oauth(config)
        return await provider.authorize_redirect_for_tenant(
            request,
            host_tenant.tenant_id,
            tenant_oauth,
            redirect_uri=_custom_domain_callback_uri(host_tenant),
        )

    if host_tenant is not None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Single sign-on is not set up for this organization.",
        )

    # Fall back to global OIDC.
    provider = _get_oidc_provider()
    return await provider.authorize_redirect(request)


@router.get("/callback", name="oidc_callback")
async def oidc_callback(request: Request, response: Response):
    """Handle the IdP callback after user authenticates."""
    from backend.api.auth import _set_auth_cookies

    _require_sso_entitlement()
    provider = _get_oidc_provider()

    # Read the tenant_id stored during /authorize (may be absent for
    # global OIDC flows).
    raw_tid = request.session.pop("_oidc_tenant_id", None)
    tenant_id: Optional[uuid.UUID] = None
    tenant_oauth = None

    if raw_tid:
        try:
            tenant_id = uuid.UUID(raw_tid)
        except ValueError:
            logger.warning("OIDC callback: malformed _oidc_tenant_id in session: %s", raw_tid)

    # Checked before the code is exchanged: an identity from another tenant's
    # IdP must never be resolved, provisioned or turned into a session here.
    host_tenant = await resolve_request_host_tenant_async(request)
    if host_tenant is not None and host_tenant.tenant_id != tenant_id:
        # The sign-in began for another tenant (or for the deployment IdP);
        # its identity must not become a session on this tenant's domain.
        logger.warning(
            "OIDC callback on %s carried tenant %s; refusing", host_tenant.domain, tenant_id
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This sign-in was started for a different organization.",
        )

    if tenant_id is not None:
        from backend.api.deps import get_session
        from backend.enterprise.tenants.oidc_service import get_config, get_tenant_oauth

        with get_session() as session:
            if not tenant_plan_includes(session, tenant_id, "sso"):
                # The organization's plan stopped including SSO since /authorize.
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Single sign-on is not part of this organization's plan.",
                )
            config = get_config(session, tenant_id=tenant_id)

        if config is not None and config.enabled:
            tenant_oauth = get_tenant_oauth(config)

    try:
        token = await provider.handle_callback(
            request,
            tenant_id=tenant_id,
            tenant_oauth=tenant_oauth,
        )
    except ValueError as exc:
        logger.warning("OIDC callback failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc

    if host_tenant is not None:
        frontend_url = host_tenant.origin
    else:
        frontend_url = settings.frontend_url or (
            settings.cors_origins[0] if settings.cors_origins else "/"
        )
    next_path = request.session.pop("_oidc_next", "/")
    if not isinstance(next_path, str) or not _is_safe_relative_path(next_path):
        next_path = "/"
    target = frontend_url if next_path == "/" else f"{frontend_url.rstrip('/')}{next_path}"
    redirect = RedirectResponse(url=target, status_code=status.HTTP_302_FOUND)
    _set_auth_cookies(redirect, token, request)
    return redirect
