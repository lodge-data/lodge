"""Managed-deployment commercial entitlement gates."""

from __future__ import annotations

from typing import NoReturn

from fastapi import HTTPException, status

from backend.config import Settings, settings
from backend.config.enterprise import DEPLOYMENT_PLAN_BUSINESS

SSO_DISABLED_DETAIL = "SSO add-on is not enabled for this deployment."
SCIM_DISABLED_DETAIL = "SCIM add-on is not enabled for this deployment."
AUDIT_DESTINATIONS_DISABLED_DETAIL = (
    "Audit event streaming is an Enterprise feature and is not enabled for this deployment."
)
LODGE_AI_DISABLED_DETAIL = (
    "The Lodge-AI entity encoder is an Enterprise feature and is not enabled for this deployment."
)
ENTERPRISE_ADMIN_DISABLED_DETAIL = (
    "This admin surface is an Enterprise feature and is not enabled for this deployment."
)


def business_plan(cfg: Settings | None = None) -> bool:
    return (cfg or settings).deployment_plan == DEPLOYMENT_PLAN_BUSINESS


def sso_entitled(cfg: Settings | None = None) -> bool:
    return (cfg or settings).entitlement_sso_enabled and not business_plan(cfg)


def scim_entitled(cfg: Settings | None = None) -> bool:
    return (cfg or settings).entitlement_scim_enabled and not business_plan(cfg)


def ldap_entitled(cfg: Settings | None = None) -> bool:
    return (cfg or settings).entitlement_ldap_enabled and not business_plan(cfg)


def oidc_available(cfg: Settings | None = None) -> bool:
    return sso_entitled(cfg) and (cfg or settings).oidc_enabled


def saml_available(cfg: Settings | None = None) -> bool:
    return sso_entitled(cfg) and (cfg or settings).saml_enabled


def scim_available(cfg: Settings | None = None) -> bool:
    return scim_entitled(cfg) and bool((cfg or settings).scim_auth_token)


def audit_destinations_entitled(cfg: Settings | None = None) -> bool:
    """External SIEM/audit-event streaming: Enterprise plan only."""
    return not business_plan(cfg)


def enterprise_admin_entitled(cfg: Settings | None = None) -> bool:
    """The Enterprise operator/compliance admin suite (tenant lifecycle,
    exports, shares, invitations, billing/usage/cost reports, audit
    viewers, compliance reports): Enterprise plan only."""
    return not business_plan(cfg)


def lodge_ai_scoring_entitled(cfg: Settings | None = None) -> bool:
    """Enterprise entitlement for the M2 encoder and deployment-wide M3 endpoint.

    Project-bound M3 publications have their own standard-offering access path.
    """
    return not business_plan(cfg)


def _raise_forbidden(detail: str) -> NoReturn:
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def require_sso_entitlement() -> None:
    if not sso_entitled():
        _raise_forbidden(SSO_DISABLED_DETAIL)


def require_scim_entitlement() -> None:
    if not scim_entitled():
        _raise_forbidden(SCIM_DISABLED_DETAIL)


def require_audit_destinations_entitlement() -> None:
    if not audit_destinations_entitled():
        _raise_forbidden(AUDIT_DESTINATIONS_DISABLED_DETAIL)


def require_enterprise_admin_entitlement() -> None:
    if not enterprise_admin_entitled():
        _raise_forbidden(ENTERPRISE_ADMIN_DISABLED_DETAIL)
