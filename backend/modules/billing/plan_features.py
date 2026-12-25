"""Which enterprise features a self-serve organization's plan includes.

The deployment gates in ``backend.enterprise.entitlements`` decide whether a
feature exists on this deployment at all. On top of them, a self-serve
organization (``Tenant.plan`` ``starter`` or ``growth``) gets only what its
plan includes:

==================  =======  ======  ==========
Feature             Starter  Growth  Enterprise
==================  =======  ======  ==========
SSO (SAML, OIDC)    no       yes     yes
SCIM                no       yes     yes
Audit log           no       yes     yes
Audit streaming     no       yes     yes
Compliance suite    no       no      yes
==================  =======  ======  ==========

The compliance suite is FERPA, IRB, export controls, security review and the
compliance reports. A trial gets its chosen plan's features. A funded or
enterprise organization, and any request with no organization, is never
narrowed here. A downgrade keeps every configuration row (an SSO setup, an
audit destination): the feature stops working and returns on an upgrade.
"""

from __future__ import annotations

import uuid
from typing import Literal, get_args

from fastapi import HTTPException, status
from sqlmodel import Session

from backend.models.tenants.tenants import Tenant
from backend.modules.metering.write_gate import BILLING_PAGE

PlanFeature = Literal["sso", "scim", "audit_log", "audit_streaming", "compliance"]
PLAN_FEATURE_KEYS: tuple[PlanFeature, ...] = get_args(PlanFeature)

#: What each self-serve plan includes. A plan not listed here is not
#: self-serve and is never narrowed.
PLAN_FEATURES: dict[str, frozenset[PlanFeature]] = {
    "starter": frozenset(),
    "growth": frozenset({"sso", "scim", "audit_log", "audit_streaming"}),
}

FEATURE_UNAVAILABLE = "plan_feature_unavailable"

_FEATURE_NAMES: dict[PlanFeature, str] = {
    "sso": "Single sign-on",
    "scim": "SCIM provisioning",
    "audit_log": "The audit log",
    "audit_streaming": "Audit event streaming",
    "compliance": "The compliance suite",
}


def plan_includes(tenant: Tenant | None, feature: PlanFeature) -> bool:
    """Whether the organization's plan includes ``feature``. True when not self-serve."""
    if tenant is None:
        return True
    included = PLAN_FEATURES.get(tenant.plan)
    return included is None or feature in included


def _load(session: Session, tenant_id: uuid.UUID | None) -> Tenant | None:
    return session.get(Tenant, tenant_id) if tenant_id is not None else None


def tenant_plan_includes(
    session: Session, tenant_id: uuid.UUID | None, feature: PlanFeature
) -> bool:
    """``plan_includes`` by id; no organization and a missing row are never narrowed."""
    return plan_includes(_load(session, tenant_id), feature)


def feature_message(tenant: Tenant, feature: PlanFeature) -> str:
    name = _FEATURE_NAMES[feature]
    if feature == "compliance" or tenant.plan == "growth":
        return f"{name} is part of the Enterprise plan. Contact us about Enterprise to use it."
    return (
        f"{name} is part of the Growth plan. "
        "An administrator can upgrade this organization in Billing & Usage."
    )


def feature_refusal(tenant: Tenant, feature: PlanFeature) -> HTTPException:
    """The 402 for a feature the organization's plan does not include."""
    return HTTPException(
        status_code=status.HTTP_402_PAYMENT_REQUIRED,
        detail={
            "code": FEATURE_UNAVAILABLE,
            "feature": feature,
            "plan": tenant.plan,
            "message": feature_message(tenant, feature),
            "billing_url": BILLING_PAGE,
        },
    )


class PlanFeatureUnavailableError(Exception):
    """A non-HTTP caller (SCIM) reached a feature the organization's plan lacks."""


def check_plan_includes(
    session: Session, tenant_id: uuid.UUID | None, feature: PlanFeature
) -> None:
    """Raise ``PlanFeatureUnavailableError`` when the plan does not include ``feature``."""
    tenant = _load(session, tenant_id)
    if tenant is not None and not plan_includes(tenant, feature):
        raise PlanFeatureUnavailableError(feature_message(tenant, feature))


def ensure_plan_includes(
    session: Session, tenant_id: uuid.UUID | None, feature: PlanFeature
) -> None:
    """Raise the 402 when the organization's plan does not include ``feature``."""
    tenant = _load(session, tenant_id)
    if tenant is not None and not plan_includes(tenant, feature):
        raise feature_refusal(tenant, feature)


def plan_feature_flags(tenant: Tenant | None) -> dict[PlanFeature, bool]:
    """Every feature's flag for one organization, for the admin UI."""
    return {feature: plan_includes(tenant, feature) for feature in PLAN_FEATURE_KEYS}
