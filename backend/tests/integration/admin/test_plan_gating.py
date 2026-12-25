"""Per-organization plan gating: user, project and job limits, and plan features."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.config import settings
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.billing import free_plan
from backend.modules.billing.free_plan import start_free_plan
from backend.modules.billing.plan_limits import job_slot_wait_message, plan_limits
from backend.modules.billing.plans import apply_plan, put_preset_in_force
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.metering.presets import FREE_PRESET
from backend.modules.metering.resources import admit_resources
from backend.modules.metering.write_gate import BILLING_PAGE
from backend.tests.api.access.oauth_mcp_support import (  # noqa: F401 - fixture import
    make_user,
    no_admission_maintenance,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_admission_maintenance")]


def _bearer(user: User) -> dict[str, str]:
    import backend.core.auth.tokens as tokens

    return {"Authorization": f"Bearer {tokens.issue_token_pair(user).access_token}"}


def _on_plan(session: Session, tenant: Tenant, plan: str) -> Tenant:
    if plan == "free":
        put_preset_in_force(session, tenant, "free", FREE_PRESET)
    else:
        apply_plan(session, tenant, plan)
    tenant.billing_state = "active"
    session.add(tenant)
    session.commit()
    session.refresh(tenant)
    return tenant


def _fill_users(session: Session, tenant_id: uuid.UUID, count: int) -> None:
    for _ in range(count):
        make_user(session, tenant_id=tenant_id)


def _fill_projects(session: Session, tenant_id: uuid.UUID, owner: User, count: int) -> None:
    for index in range(count):
        session.add(Project(name=f"Existing {index}", owner_id=owner.id, tenant_id=tenant_id))
    session.commit()


def _create_user(client: TestClient, admin: User) -> object:
    return client.post(
        "/api/admin/users",
        json={"email": f"new-{uuid.uuid4().hex[:8]}@test.local", "display_name": "New"},
        headers=_bearer(admin),
    )


# Users.


def test_starter_refuses_the_sixth_user_with_the_plan_limit_and_billing_link(
    client: TestClient, db_session: Session, provisioned_tenant: Tenant
) -> None:
    tenant = _on_plan(db_session, provisioned_tenant, "starter")
    admin = make_user(db_session, tenant_id=tenant.id, is_admin=True)
    _fill_users(db_session, tenant.id, 4)

    refused = _create_user(client, admin)

    assert refused.status_code == 402, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == "user_limit_reached"
    assert (detail["limit"], detail["current"], detail["plan"]) == (5, 5, "starter")
    assert detail["billing_url"] == BILLING_PAGE
    assert "upgrade to Growth" in detail["message"]
    assert "workspace" not in detail["message"].lower()


def test_starter_admits_users_up_to_its_limit(
    client: TestClient, db_session: Session, provisioned_tenant: Tenant
) -> None:
    tenant = _on_plan(db_session, provisioned_tenant, "starter")
    admin = make_user(db_session, tenant_id=tenant.id, is_admin=True)
    _fill_users(db_session, tenant.id, 3)

    created = _create_user(client, admin)

    assert created.status_code == 201, created.text


def test_growth_admits_users_past_the_starter_limit(
    client: TestClient, db_session: Session, provisioned_tenant: Tenant
) -> None:
    tenant = _on_plan(db_session, provisioned_tenant, "growth")
    admin = make_user(db_session, tenant_id=tenant.id, is_admin=True)
    _fill_users(db_session, tenant.id, 10)

    created = _create_user(client, admin)

    assert created.status_code == 201, created.text


def test_a_downgrade_keeps_every_user_and_blocks_new_and_reactivated_ones(
    client: TestClient, db_session: Session, provisioned_tenant: Tenant
) -> None:
    tenant = _on_plan(db_session, provisioned_tenant, "growth")
    admin = make_user(db_session, tenant_id=tenant.id, is_admin=True)
    _fill_users(db_session, tenant.id, 7)
    dormant = make_user(db_session, tenant_id=tenant.id)
    db_session.get(User, dormant.id).is_active = False
    db_session.commit()

    _on_plan(db_session, tenant, "starter")

    active = db_session.exec(
        select(User).where(User.tenant_id == tenant.id, User.is_active == True)  # noqa: E712
    ).all()
    assert len(active) == 8
    refused = _create_user(client, admin)
    assert refused.status_code == 402
    assert refused.json()["detail"]["current"] == 8
    reactivate = client.patch(
        f"/api/admin/users/{dormant.id}", json={"is_active": True}, headers=_bearer(admin)
    )
    assert reactivate.status_code == 402, reactivate.text
    assert reactivate.json()["detail"]["code"] == "user_limit_reached"


def test_an_enterprise_cap_keeps_its_plain_403(
    client: TestClient, db_session: Session, provisioned_tenant: Tenant
) -> None:
    provisioned_tenant.settings_json = {**provisioned_tenant.settings_json, "max_users": 1}
    db_session.add(provisioned_tenant)
    db_session.commit()
    admin = make_user(db_session, tenant_id=provisioned_tenant.id, is_admin=True)

    refused = _create_user(client, admin)

    assert provisioned_tenant.plan == "enterprise"
    assert refused.status_code == 403
    assert isinstance(refused.json()["detail"], str)


# Projects.


def test_starter_refuses_the_fourth_project(
    client: TestClient, db_session: Session, provisioned_tenant: Tenant
) -> None:
    tenant = _on_plan(db_session, provisioned_tenant, "starter")
    admin = make_user(db_session, tenant_id=tenant.id, is_admin=True)
    _fill_projects(db_session, tenant.id, admin, 3)

    refused = client.post("/api/projects", json={"name": "Fourth"}, headers=_bearer(admin))

    assert refused.status_code == 402, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == "project_limit_reached"
    assert (detail["limit"], detail["current"]) == (3, 3)
    assert detail["billing_url"] == BILLING_PAGE


def test_free_refuses_the_third_project_with_the_free_402(
    client: TestClient, db_session: Session, provisioned_tenant: Tenant
) -> None:
    tenant = _on_plan(db_session, provisioned_tenant, "free")
    admin = make_user(db_session, tenant_id=tenant.id, is_admin=True)
    _fill_projects(db_session, tenant.id, admin, 2)

    refused = client.post("/api/projects", json={"name": "Third"}, headers=_bearer(admin))

    assert refused.status_code == 402, refused.text
    detail = refused.json()["detail"]
    assert (detail["code"], detail["resource"]) == ("free_limit_reached", "projects")
    assert (detail["limit"], detail["current"]) == (2, 2)
    assert detail["billing_url"] == BILLING_PAGE
    assert "ai_settings_url" not in detail
    assert "Upgrade" in detail["message"] and "trial" not in detail["message"].lower()


def test_free_refuses_the_fourth_user_with_the_free_402(
    client: TestClient, db_session: Session, provisioned_tenant: Tenant
) -> None:
    tenant = _on_plan(db_session, provisioned_tenant, "free")
    admin = make_user(db_session, tenant_id=tenant.id, is_admin=True)
    _fill_users(db_session, tenant.id, 2)

    refused = _create_user(client, admin)

    assert refused.status_code == 402, refused.text
    detail = refused.json()["detail"]
    assert (detail["code"], detail["resource"]) == ("free_limit_reached", "users")
    assert (detail["limit"], detail["current"]) == (3, 3)


def test_free_runs_one_job_at_a_time_and_says_upgrading_runs_more(
    db_session: Session, provisioned_tenant: Tenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The AI credit is not under test here; starting Free also measures the
    # new organization's database usage, which job admission needs.
    monkeypatch.setattr(free_plan, "grant_free_ai_credit", lambda _session, _tenant: None)
    start_free_plan(db_session, provisioned_tenant)
    db_session.commit()
    tenant = provisioned_tenant

    _admit_job(db_session, tenant.id)
    with pytest.raises(AdmissionRefused) as refused:
        _admit_job(db_session, tenant.id)

    assert refused.value.reason == "concurrency_exhausted"
    message = job_slot_wait_message(db_session, tenant.id)
    assert message is not None
    assert "runs 1 job at a time" in message and "Upgrade" in message


def test_growth_has_no_project_limit(
    client: TestClient, db_session: Session, provisioned_tenant: Tenant
) -> None:
    tenant = _on_plan(db_session, provisioned_tenant, "growth")
    admin = make_user(db_session, tenant_id=tenant.id, is_admin=True)
    _fill_projects(db_session, tenant.id, admin, 6)

    created = client.post("/api/projects", json={"name": "Seventh"}, headers=_bearer(admin))

    assert created.status_code == 201, created.text


def test_a_downgrade_keeps_every_project_and_blocks_new_ones(
    client: TestClient, db_session: Session, provisioned_tenant: Tenant
) -> None:
    tenant = _on_plan(db_session, provisioned_tenant, "growth")
    admin = make_user(db_session, tenant_id=tenant.id, is_admin=True)
    _fill_projects(db_session, tenant.id, admin, 5)

    _on_plan(db_session, tenant, "starter")
    refused = client.post("/api/projects", json={"name": "Sixth"}, headers=_bearer(admin))

    assert refused.status_code == 402
    projects = db_session.exec(select(Project).where(Project.tenant_id == tenant.id)).all()
    assert len(projects) == 5


# Invitations.


def test_pending_invitations_hold_seats(
    client: TestClient, db_session: Session, provisioned_tenant: Tenant, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "entitlement_sso_enabled", True)
    tenant = _on_plan(db_session, provisioned_tenant, "growth")
    tenant.settings_json = {**tenant.settings_json, "max_users": 3}
    db_session.add(tenant)
    db_session.commit()
    admin = make_user(db_session, tenant_id=tenant.id, is_admin=True)
    _fill_users(db_session, tenant.id, 1)
    monkeypatch.setattr(
        "backend.enterprise.api.admin_invitations._require_domain_allowed", lambda *a: None
    )
    monkeypatch.setattr(
        "backend.enterprise.api.admin_invitations._require_tenant_owns_domain", lambda *a: None
    )

    first = client.post(
        "/api/admin/invitations", json={"email": "one@test.local"}, headers=_bearer(admin)
    )
    second = client.post(
        "/api/admin/invitations", json={"email": "two@test.local"}, headers=_bearer(admin)
    )

    assert first.status_code == 201, first.text
    assert second.status_code == 402, second.text
    detail = second.json()["detail"]
    assert detail["code"] == "user_limit_reached"
    assert (detail["limit"], detail["current"]) == (3, 3)


# Plan features.


@pytest.mark.parametrize(
    ("plan", "path", "allowed"),
    [
        ("starter", "/api/admin/audit-destinations", False),
        ("growth", "/api/admin/audit-destinations", True),
        ("starter", "/api/admin/audit", False),
        ("growth", "/api/admin/audit", True),
        ("growth", "/api/admin/compliance/controls", False),
        ("growth", "/api/admin/security-review", False),
    ],
)
def test_plan_features_gate_admin_surfaces(
    client: TestClient,
    db_session: Session,
    provisioned_tenant: Tenant,
    plan: str,
    path: str,
    allowed: bool,
) -> None:
    tenant = _on_plan(db_session, provisioned_tenant, plan)
    admin = make_user(db_session, tenant_id=tenant.id, is_admin=True)

    response = client.get(path, headers=_bearer(admin))

    if allowed:
        assert response.status_code != 402, response.text
    else:
        assert response.status_code == 402, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "plan_feature_unavailable"
        assert detail["billing_url"] == BILLING_PAGE


def test_enterprise_organizations_keep_every_admin_surface(
    client: TestClient, db_session: Session, provisioned_tenant: Tenant
) -> None:
    admin = make_user(db_session, tenant_id=provisioned_tenant.id, is_admin=True)

    for path in ("/api/admin/audit", "/api/admin/security-review"):
        response = client.get(path, headers=_bearer(admin))
        assert response.status_code != 402, (path, response.text)


def test_admin_access_reports_the_plan_narrowed_entitlements(
    client: TestClient, db_session: Session, provisioned_tenant: Tenant, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "entitlement_sso_enabled", True)
    tenant = _on_plan(db_session, provisioned_tenant, "starter")
    admin = make_user(db_session, tenant_id=tenant.id, is_admin=True)

    starter = client.get("/api/auth/me/admin-access", headers=_bearer(admin)).json()
    _on_plan(db_session, tenant, "growth")
    growth = client.get("/api/auth/me/admin-access", headers=_bearer(admin)).json()

    assert starter["entitlements"]["organization_plan"] == "starter"
    assert starter["entitlements"]["sso"] is False
    assert starter["entitlements"]["audit_log"] is False
    assert starter["entitlements"]["enterprise_admin"] is True
    assert growth["entitlements"]["sso"] is True
    assert growth["entitlements"]["audit_destinations"] is True
    assert growth["entitlements"]["compliance"] is False


# Jobs.


def _admit_job(session: Session, tenant_id: uuid.UUID) -> None:
    admit_resources(
        session,
        tenant_id=tenant_id,
        project_id=None,
        quantities={"compute_ms": 1},
        operation_id=uuid.uuid4(),
        kind="job",
    )


@pytest.mark.parametrize(("plan", "slots"), [("starter", 2), ("growth", 5)])
def test_job_concurrency_follows_the_plan(
    db_session: Session, provisioned_tenant: Tenant, plan: str, slots: int
) -> None:
    tenant = _on_plan(db_session, provisioned_tenant, plan)

    for _ in range(slots):
        _admit_job(db_session, tenant.id)
    with pytest.raises(AdmissionRefused) as refused:
        _admit_job(db_session, tenant.id)

    assert refused.value.reason == "concurrency_exhausted"
    assert plan_limits(db_session, tenant)["concurrent_jobs"] == {"used": slots, "limit": slots}
    message = job_slot_wait_message(db_session, tenant.id)
    assert message is not None and f"runs {slots} jobs at once" in message


def test_enterprise_jobs_get_no_plan_wait_message(
    db_session: Session, provisioned_tenant: Tenant
) -> None:
    assert job_slot_wait_message(db_session, provisioned_tenant.id) is None


# Billing page.


def test_billing_summary_reports_usage_against_each_limit(
    client: TestClient, db_session: Session, provisioned_tenant: Tenant
) -> None:
    tenant = _on_plan(db_session, provisioned_tenant, "starter")
    admin = make_user(db_session, tenant_id=tenant.id, is_admin=True)
    _fill_projects(db_session, tenant.id, admin, 2)

    summary = client.get("/api/billing/self", headers=_bearer(admin))

    assert summary.status_code == 200, summary.text
    limits = summary.json()["limits"]
    assert limits["users"] == {"used": 1, "limit": 5}
    assert limits["projects"] == {"used": 2, "limit": 3}
    assert limits["concurrent_jobs"]["limit"] == 2
