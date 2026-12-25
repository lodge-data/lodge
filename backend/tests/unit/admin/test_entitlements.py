from __future__ import annotations

import pytest
from fastapi import HTTPException

from backend.config import settings
from backend.config.enterprise import BUSINESS_PLAN_MAX_USERS, EnterpriseSettings
from backend.enterprise.entitlements import (
    audit_destinations_entitled,
    business_plan,
    lodge_ai_scoring_entitled,
    oidc_available,
    require_audit_destinations_entitlement,
    require_scim_entitlement,
    require_sso_entitlement,
    saml_available,
    scim_available,
    sso_entitled,
)


def test_effective_auth_surfaces_require_entitlement(monkeypatch) -> None:
    monkeypatch.setattr(settings, "entitlement_sso_enabled", False)
    monkeypatch.setattr(settings, "entitlement_scim_enabled", False)
    monkeypatch.setattr(settings, "oidc_enabled", True)
    monkeypatch.setattr(settings, "saml_enabled", True)
    monkeypatch.setattr(settings, "scim_auth_token", "configured")

    assert oidc_available() is False
    assert saml_available() is False
    assert scim_available() is False

    monkeypatch.setattr(settings, "entitlement_sso_enabled", True)
    monkeypatch.setattr(settings, "entitlement_scim_enabled", True)

    assert oidc_available() is True
    assert saml_available() is True
    assert scim_available() is True


def test_dependency_guards_raise_403_when_not_entitled(monkeypatch) -> None:
    monkeypatch.setattr(settings, "entitlement_sso_enabled", False)
    monkeypatch.setattr(settings, "entitlement_scim_enabled", False)

    with pytest.raises(HTTPException) as sso_exc:
        require_sso_entitlement()
    assert sso_exc.value.status_code == 403
    assert "SSO add-on" in sso_exc.value.detail

    with pytest.raises(HTTPException) as scim_exc:
        require_scim_entitlement()
    assert scim_exc.value.status_code == 403
    assert "SCIM add-on" in scim_exc.value.detail


def test_business_plan_overrides_entitlement_flags_at_read_time(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deployment_plan", "business")
    monkeypatch.setattr(settings, "entitlement_sso_enabled", True)
    monkeypatch.setattr(settings, "entitlement_scim_enabled", True)
    monkeypatch.setattr(settings, "entitlement_ldap_enabled", True)

    from backend.enterprise.entitlements import ldap_entitled, scim_entitled

    assert sso_entitled() is False
    assert scim_entitled() is False
    assert ldap_entitled() is False


def test_business_plan_clamps_deployment_user_cap() -> None:
    assert (
        EnterpriseSettings(deployment_plan="business").deployment_max_users
        == BUSINESS_PLAN_MAX_USERS
    )
    assert (
        EnterpriseSettings(
            deployment_plan="business", deployment_max_users=500
        ).deployment_max_users
        == BUSINESS_PLAN_MAX_USERS
    )
    assert (
        EnterpriseSettings(deployment_plan="business", deployment_max_users=5).deployment_max_users
        == 5
    )


def test_enterprise_plan_leaves_configuration_untouched() -> None:
    cfg = EnterpriseSettings(
        deployment_plan="enterprise",
        entitlement_sso_enabled=True,
        deployment_max_users=500,
    )

    assert cfg.entitlement_sso_enabled is True
    assert cfg.deployment_max_users == 500
    assert sso_entitled(cfg) is True


def test_plan_gated_helpers_follow_deployment_plan(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deployment_plan", "business")
    assert business_plan() is True
    assert audit_destinations_entitled() is False
    assert lodge_ai_scoring_entitled() is False

    monkeypatch.setattr(settings, "deployment_plan", "enterprise")
    assert business_plan() is False
    assert audit_destinations_entitled() is True
    assert lodge_ai_scoring_entitled() is True


def test_audit_destinations_guard_raises_403_on_business(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deployment_plan", "business")

    with pytest.raises(HTTPException) as exc:
        require_audit_destinations_entitlement()
    assert exc.value.status_code == 403
    assert "Enterprise" in exc.value.detail
