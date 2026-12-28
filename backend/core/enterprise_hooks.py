"""Single open-core extension bridge into optional ``backend.enterprise`` modules.

Core modules must never import ``backend.enterprise.*`` directly; they call
through this module so Lodge boots and runs cleanly as a standalone community
core when ``backend/enterprise/`` is absent or ``LODGE_EDITION=community``.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

from fastapi import APIRouter, FastAPI, HTTPException, Request, status

from backend.config import Settings, settings
from backend.core.auth.base import AuthProvider, AuthUser
from backend.core.auth.local import LocalAuthProvider

if TYPE_CHECKING:
    from sqlmodel import Session

LODGE_AI_DISABLED_DETAIL = (
    "The Lodge-AI entity encoder is an Enterprise feature and is not enabled for this deployment."
)
_ENTERPRISE_REQUIRED_DETAIL = (
    "This feature requires Lodge Enterprise and is not enabled in the community edition."
)


def enterprise_enabled() -> bool:
    """Return True when ``backend.enterprise`` is installed and not disabled."""
    if os.environ.get("LODGE_EDITION", "").strip().lower() == "community":
        return False
    return importlib.util.find_spec("backend.enterprise") is not None


# ---------------------------------------------------------------------------
# App startup, middleware, routers, and auth provider
# ---------------------------------------------------------------------------


def register_enterprise_middleware(app: FastAPI) -> None:
    if not enterprise_enabled():
        return
    from backend.enterprise.middleware.api_call_metering import ApiCallMeteringMiddleware

    app.add_middleware(ApiCallMeteringMiddleware)


def _community_auth_config_router() -> APIRouter:
    """Public auth-capability config endpoints so the Login UI renders in community edition."""
    from backend.core.auth.google.signin import google_signin_enabled
    from backend.core.auth.microsoft.signin import microsoft_signin_enabled

    router = APIRouter(tags=["auth"])

    @router.get("/auth/oidc/config")
    async def community_oidc_config() -> dict[str, Any]:
        return {
            "oidc_enabled": False,
            "provider_name": None,
            "microsoft_enabled": microsoft_signin_enabled(),
            "google_enabled": google_signin_enabled(),
        }

    @router.get("/auth/saml/config")
    async def community_saml_config() -> dict[str, Any]:
        return {
            "saml_enabled": False,
            "provider_name": None,
        }

    return router


def enterprise_routers() -> tuple[APIRouter, ...]:
    if not enterprise_enabled():
        return (_community_auth_config_router(),)
    from backend.enterprise.routes import enterprise_routers as _enterprise_routers

    return _enterprise_routers()


def configure_auth_provider(
    *,
    session_factory: Callable[[], "Session"],
    logger: logging.Logger,
) -> AuthProvider:
    if not enterprise_enabled():
        logger.info("Local auth enabled (community edition)")
        return LocalAuthProvider(session_factory=session_factory)
    from backend.enterprise.auth import configure_enterprise_auth_provider

    return configure_enterprise_auth_provider(session_factory=session_factory, logger=logger)


# ---------------------------------------------------------------------------
# Entitlements & plan-feature gates
# ---------------------------------------------------------------------------


def sso_entitled(cfg: Settings | None = None) -> bool:
    if not enterprise_enabled():
        return False
    from backend.enterprise.entitlements import sso_entitled as _impl

    return _impl(cfg)


def scim_entitled(cfg: Settings | None = None) -> bool:
    if not enterprise_enabled():
        return False
    from backend.enterprise.entitlements import scim_entitled as _impl

    return _impl(cfg)


def ldap_entitled(cfg: Settings | None = None) -> bool:
    if not enterprise_enabled():
        return False
    from backend.enterprise.entitlements import ldap_entitled as _impl

    return _impl(cfg)


def oidc_available(cfg: Settings | None = None) -> bool:
    if not enterprise_enabled():
        return False
    from backend.enterprise.entitlements import oidc_available as _impl

    return _impl(cfg)


def saml_available(cfg: Settings | None = None) -> bool:
    if not enterprise_enabled():
        return False
    from backend.enterprise.entitlements import saml_available as _impl

    return _impl(cfg)


def scim_available(cfg: Settings | None = None) -> bool:
    if not enterprise_enabled():
        return False
    from backend.enterprise.entitlements import scim_available as _impl

    return _impl(cfg)


def audit_destinations_entitled(cfg: Settings | None = None) -> bool:
    if not enterprise_enabled():
        return False
    from backend.enterprise.entitlements import audit_destinations_entitled as _impl

    return _impl(cfg)


def format_audit_delivery(kind: str, **event: Any) -> bytes:
    """Body of one audit event for a SIEM; call only when ``audit_destinations_entitled``."""
    from backend.enterprise.audit.siem import format_for_kind

    return format_for_kind(kind, **event)


def audit_delivery_headers(**delivery: Any) -> dict[str, str]:
    """Headers for ``format_audit_delivery``'s body, signed for the destination."""
    from backend.enterprise.audit.siem import build_delivery_headers

    return build_delivery_headers(**delivery)


def enterprise_admin_entitled(cfg: Settings | None = None) -> bool:
    if not enterprise_enabled():
        return False
    from backend.enterprise.entitlements import enterprise_admin_entitled as _impl

    return _impl(cfg)


def lodge_ai_scoring_entitled(cfg: Settings | None = None) -> bool:
    if not enterprise_enabled():
        return False
    from backend.enterprise.entitlements import lodge_ai_scoring_entitled as _impl

    return _impl(cfg)


def require_enterprise_admin_entitlement() -> None:
    if not enterprise_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=_ENTERPRISE_REQUIRED_DETAIL
        )
    from backend.enterprise.entitlements import require_enterprise_admin_entitlement as _impl

    _impl()


def require_audit_destinations_entitlement() -> None:
    if not enterprise_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=_ENTERPRISE_REQUIRED_DETAIL
        )
    from backend.enterprise.entitlements import require_audit_destinations_entitlement as _impl

    _impl()


def require_plan_feature(feature: Any) -> Callable[..., None]:
    if not enterprise_enabled():

        def _community_refuse() -> None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail=_ENTERPRISE_REQUIRED_DETAIL
            )

        return _community_refuse
    from backend.enterprise.plan_entitlements import require_plan_feature as _impl

    return _impl(feature)


# ---------------------------------------------------------------------------
# Request host & custom domains
# ---------------------------------------------------------------------------


def _single_header_value(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    candidate = value.strip()
    if not candidate or "," in candidate:
        return None
    return candidate


def configured_frontend_origin() -> Optional[str]:
    return (settings.frontend_url or "").strip().rstrip("/") or None


def request_host(request: Request) -> Optional[str]:
    if enterprise_enabled():
        from backend.enterprise.tenants.request_host import request_host as _impl

        return _impl(request)
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-host")
        if forwarded is not None:
            return _single_header_value(forwarded)
    return _single_header_value(request.headers.get("host"))


def forget_cached_hosts() -> None:
    """Drop cached host answers; the community edition keeps none."""
    if not enterprise_enabled():
        return
    from backend.enterprise.tenants.request_host import forget_cached_hosts as _impl

    _impl()


def resolve_request_host_tenant(request: Request) -> Any:
    if not enterprise_enabled():
        return None
    from backend.enterprise.tenants.request_host import resolve_request_host_tenant as _impl

    return _impl(request)


async def resolve_request_host_tenant_async(request: Request) -> Any:
    if not enterprise_enabled():
        return None
    from backend.enterprise.tenants.request_host import (
        resolve_request_host_tenant_async as _impl,
    )

    return await _impl(request)


def request_public_origin(request: Request) -> Optional[str]:
    if not enterprise_enabled():
        return configured_frontend_origin()
    from backend.enterprise.tenants.request_host import request_public_origin as _impl

    return _impl(request)


async def request_public_origin_async(request: Request) -> Optional[str]:
    if not enterprise_enabled():
        return configured_frontend_origin()
    from backend.enterprise.tenants.request_host import request_public_origin_async as _impl

    return await _impl(request)


def link_origin(tenant_id: Optional[uuid.UUID]) -> Optional[str]:
    if not enterprise_enabled():
        return configured_frontend_origin()
    from backend.enterprise.tenants.domains import link_origin as _impl

    return _impl(tenant_id)


def recheck_verified_domain(*args: Any, **kwargs: Any) -> Any:
    if not enterprise_enabled():
        return None
    from backend.enterprise.tenants.domains import recheck_verified_domain as _impl

    return _impl(*args, **kwargs)


def verified_hostnames(session: "Session") -> list[str]:
    if not enterprise_enabled():
        return []
    from backend.enterprise.tenants.domains import verified_hostnames as _impl

    return _impl(session)


# ---------------------------------------------------------------------------
# Quotas, founder control plane, and tenant OIDC config
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _CommunityQuotaStatus:
    metric: str
    period: str
    used: int
    limit: int
    exceeded: bool
    remaining: int


def quota_status_for_row(session: "Session", row: Any, *, now: Any = None) -> Any:
    if not enterprise_enabled():
        limit = int(getattr(row, "limit_value", 0) or 0)
        return _CommunityQuotaStatus(
            metric=str(getattr(row, "metric", "")),
            period=str(getattr(row, "period", "")),
            used=0,
            limit=limit,
            exceeded=False,
            remaining=limit,
        )
    from backend.enterprise.metering.quotas import quota_status_for_row as _impl

    return _impl(session, row, now=now)


def assert_foundry_operator(user: AuthUser) -> AuthUser:
    """Imperative founder control-plane check for non-FastAPI callers."""
    if not enterprise_enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    from backend.enterprise.foundry_access import require_foundry_operator as _impl

    return _impl(user)


def get_foundry_operator_dependency() -> Callable[..., AuthUser]:
    """Return the active founder control-plane FastAPI dependency."""
    if not enterprise_enabled():

        def _not_found() -> AuthUser:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

        return _not_found
    from backend.enterprise.foundry_access import require_foundry_operator as _impl

    return _impl


def get_tenant_oidc_config(session: "Session", *, tenant_id: uuid.UUID) -> Any:
    if not enterprise_enabled():
        return None
    from backend.enterprise.tenants.oidc_service import get_config

    return get_config(session, tenant_id=tenant_id)


def upsert_tenant_oidc_config(*args: Any, **kwargs: Any) -> Any:
    if not enterprise_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=_ENTERPRISE_REQUIRED_DETAIL
        )
    from backend.enterprise.tenants.oidc_service import upsert_config

    return upsert_config(*args, **kwargs)
