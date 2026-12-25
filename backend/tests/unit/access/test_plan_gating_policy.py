"""The plan feature matrix and the copy of every plan refusal."""

from __future__ import annotations

import itertools

import pytest

from backend.models.tenants.tenants import Tenant
from backend.modules.billing.plan_features import (
    PLAN_FEATURE_KEYS,
    feature_message,
    plan_feature_flags,
    plan_includes,
)
from backend.modules.billing.plan_limits import limit_message

pytestmark = pytest.mark.unit


def _tenant(plan: str, billing_state: str = "active") -> Tenant:
    return Tenant(name="Org", slug="org", plan=plan, billing_state=billing_state)


def test_starter_includes_no_enterprise_feature() -> None:
    assert not any(plan_feature_flags(_tenant("starter")).values())


def test_growth_includes_sso_scim_and_audit_but_not_compliance() -> None:
    flags = plan_feature_flags(_tenant("growth"))

    assert flags == {
        "sso": True,
        "scim": True,
        "audit_log": True,
        "audit_streaming": True,
        "compliance": False,
    }


@pytest.mark.parametrize("feature", PLAN_FEATURE_KEYS)
def test_enterprise_and_no_organization_are_never_narrowed(feature: str) -> None:
    assert plan_includes(_tenant("enterprise"), feature)
    assert plan_includes(None, feature)


def _messages() -> list[str]:
    tenants = [
        _tenant(plan, state)
        for plan, state in itertools.product(("starter", "growth"), ("active", "trialing"))
    ]
    limits = [
        limit_message(tenant, key, limit=3, current=3)
        for tenant in tenants
        for key in ("max_users", "max_projects")
    ]
    features = [
        feature_message(tenant, feature) for tenant in tenants for feature in PLAN_FEATURE_KEYS
    ]
    return limits + features


@pytest.mark.parametrize("message", _messages())
def test_refusal_copy_says_organization_with_no_em_dash_or_semicolon(message: str) -> None:
    assert "workspace" not in message.lower()
    assert "—" not in message
    assert ";" not in message


def test_growth_users_point_to_enterprise_and_starter_to_growth() -> None:
    growth = limit_message(_tenant("growth"), "max_users", limit=25, current=25)
    starter = limit_message(_tenant("starter"), "max_users", limit=5, current=5)

    assert "Enterprise" in growth
    assert "upgrade to Growth" in starter
