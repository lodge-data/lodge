"""
SAML 2.0 authentication endpoints.

GET  /auth/saml/config   -- public: whether SAML is enabled
GET  /auth/saml/login    -- SP-initiated SSO redirect to IdP
POST /auth/saml/acs      -- Assertion Consumer Service (IdP posts here)
GET  /auth/saml/metadata -- SP metadata XML for IdP configuration
"""

import logging

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from fastapi.responses import Response as FastAPIResponse

from backend.config import settings
from backend.enterprise.entitlements import SSO_DISABLED_DETAIL, saml_available, sso_entitled
from backend.enterprise.tenants.request_host import resolve_request_host_tenant_async

router = APIRouter(prefix="/auth/saml", tags=["saml"])

logger = logging.getLogger(__name__)


def _base_url(request: Request) -> str:
    """Return scheme://host with no trailing slash.

    Prefers ``settings.saml_sp_base_url`` when set so operators behind
    reverse proxies don't have to trust the (attacker-controllable)
    ``Host`` header for URL construction.
    """
    if settings.saml_sp_base_url:
        return settings.saml_sp_base_url.rstrip("/")
    return f"{request.url.scheme}://{request.headers.get('host', request.url.netloc)}"


def _acs_url(request: Request) -> str:
    return f"{_base_url(request)}/api/auth/saml/acs"


def _metadata_url(request: Request) -> str:
    return f"{_base_url(request)}/api/auth/saml/metadata"


def _require_sso_entitlement() -> None:
    if not sso_entitled(settings):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=SSO_DISABLED_DETAIL,
        )


async def _refuse_on_custom_domain(request: Request) -> None:
    """SAML is configured once for the whole deployment, with one ACS URL.

    A tenant's custom domain only offers that tenant's own OIDC provider:
    the deployment assertion would set its session on the Lodge host, never
    on the custom domain.
    """
    if await resolve_request_host_tenant_async(request) is not None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="SAML sign-in is not available on this organization's domain.",
        )


@router.get("/config")
async def saml_config(request: Request) -> dict:
    """Public endpoint: tells the frontend whether SAML is enabled."""
    effective = (
        saml_available(settings) and await resolve_request_host_tenant_async(request) is None
    )
    return {
        "saml_enabled": effective,
        "provider_name": "SSO" if effective else None,
    }


@router.get("/login")
async def saml_login(request: Request):
    """Redirect the browser to the IdP for authentication."""
    _require_sso_entitlement()
    await _refuse_on_custom_domain(request)
    if not settings.saml_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SAML not configured",
        )
    from backend.enterprise.auth.saml import get_login_url

    try:
        sso_url = get_login_url(
            scheme=request.url.scheme,
            http_host=request.headers.get("host", request.url.netloc),
            acs_url=_acs_url(request),
            metadata_url=_metadata_url(request),
        )
    except Exception as exc:
        logger.error("SAML login error: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to build SAML AuthnRequest",
        ) from exc

    return RedirectResponse(url=sso_url, status_code=status.HTTP_302_FOUND)


@router.post("/acs")
async def saml_acs(request: Request):
    """Assertion Consumer Service — the IdP POSTs the signed assertion here."""
    _require_sso_entitlement()
    await _refuse_on_custom_domain(request)
    if not settings.saml_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SAML not configured",
        )
    from backend.api.auth import _set_auth_cookies
    from backend.api.deps import get_session
    from backend.enterprise.auth.saml import process_acs

    form = await request.form()
    post_data = dict(form)

    try:
        with get_session() as session:
            token = process_acs(
                scheme=request.url.scheme,
                http_host=request.headers.get("host", request.url.netloc),
                post_data=post_data,
                acs_url=_acs_url(request),
                metadata_url=_metadata_url(request),
                session=session,
            )
    except ValueError as exc:
        logger.warning("SAML ACS rejected: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc

    frontend_url = settings.frontend_url or (
        settings.cors_origins[0] if settings.cors_origins else "/"
    )
    redirect = RedirectResponse(url=frontend_url, status_code=status.HTTP_302_FOUND)
    _set_auth_cookies(redirect, token, request)
    return redirect


@router.get("/metadata")
def saml_metadata(request: Request):
    """Return SP metadata XML for IdP configuration."""
    _require_sso_entitlement()
    if not settings.saml_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SAML not configured",
        )
    from backend.enterprise.auth.saml import get_sp_metadata

    metadata_xml, errors = get_sp_metadata(
        acs_url=_acs_url(request),
        metadata_url=_metadata_url(request),
    )
    if errors:
        logger.error("SP metadata validation errors: %s", errors)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"SP metadata invalid: {'; '.join(errors)}",
        )
    return FastAPIResponse(content=metadata_xml, media_type="application/xml")
