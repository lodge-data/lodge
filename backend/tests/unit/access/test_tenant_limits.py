from __future__ import annotations

import uuid

import pytest
from sqlmodel import func, select

from backend.config import settings
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.limits import (
    TenantContextRequiredError,
    TenantLimitExceededError,
    ensure_deployment_tenant_capacity,
    ensure_tenant_project_capacity,
    ensure_tenant_user_capacity,
    resolve_project_create_tenant_id,
    tenant_seat_usage,
)
from backend.modules.tenants.service import create_tenant

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("without_default_test_tenant")]


def test_deployment_tenant_cap_blocks_new_tenant(db_session, monkeypatch) -> None:
    monkeypatch.setattr(settings, "deployment_max_tenants", 1)
    create_tenant(db_session, name="Only Tenant", slug="only-tenant")
    db_session.commit()

    with pytest.raises(TenantLimitExceededError) as exc:
        ensure_deployment_tenant_capacity(db_session)

    assert exc.value.quota_key == "deployment_max_tenants"


def test_user_cap_counts_active_tenant_users(db_session) -> None:
    tenant = Tenant(name="User Cap", slug="user-cap", settings_json={"max_users": 1})
    db_session.add(tenant)
    db_session.commit()
    db_session.add(
        User(
            email="active@example.com",
            display_name="Active",
            tenant_id=tenant.id,
            is_active=True,
        )
    )
    db_session.add(
        User(
            email="inactive@example.com",
            display_name="Inactive",
            tenant_id=tenant.id,
            is_active=False,
        )
    )
    db_session.commit()

    with pytest.raises(TenantLimitExceededError) as exc:
        ensure_tenant_user_capacity(db_session, tenant.id)

    assert exc.value.quota_key == "max_users"


def _active_users(db_session) -> int:
    """People already in the deployment, such as the signed-in fixture account."""
    return db_session.scalar(select(func.count()).select_from(User).where(User.is_active))


def test_deployment_user_cap_is_deployment_wide(db_session, monkeypatch) -> None:
    cap = _active_users(db_session) + 2
    monkeypatch.setattr(settings, "deployment_max_users", cap)
    tenant = Tenant(name="Biz Cap", slug="biz-cap", settings_json={})
    db_session.add(tenant)
    db_session.commit()
    # One tenant-scoped user + one tenantless user: the deployment cap
    # counts both, so a third seat must be refused.
    db_session.add(
        User(
            email="scoped@example.com",
            display_name="Scoped",
            tenant_id=tenant.id,
            is_active=True,
        )
    )
    db_session.add(
        User(
            email="tenantless@example.com",
            display_name="Tenantless",
            tenant_id=None,
            is_active=True,
        )
    )
    db_session.commit()

    with pytest.raises(TenantLimitExceededError) as exc:
        ensure_tenant_user_capacity(db_session, tenant.id)

    assert exc.value.quota_key == "deployment_max_users"
    assert exc.value.limit == cap
    assert exc.value.current == cap


def test_deployment_user_cap_applies_to_tenantless_users(db_session, monkeypatch) -> None:
    monkeypatch.setattr(settings, "deployment_max_users", 1)
    db_session.add(
        User(
            email="first@example.com",
            display_name="First",
            tenant_id=None,
            is_active=True,
        )
    )
    db_session.commit()

    with pytest.raises(TenantLimitExceededError):
        ensure_tenant_user_capacity(db_session, None)


def test_deployment_user_cap_ignores_tenant_quota_override(db_session, monkeypatch) -> None:
    monkeypatch.setattr(settings, "deployment_max_users", 1)
    tenant = Tenant(
        name="Override Cap",
        slug="override-cap",
        settings_json={"max_users": 100},
    )
    db_session.add(tenant)
    db_session.commit()
    db_session.add(
        User(
            email="seat@example.com",
            display_name="Seat",
            tenant_id=tenant.id,
            is_active=True,
        )
    )
    db_session.commit()

    with pytest.raises(TenantLimitExceededError) as exc:
        ensure_tenant_user_capacity(db_session, tenant.id)

    assert exc.value.limit == 1


def test_project_cap_uses_deployment_default(db_session, monkeypatch) -> None:
    monkeypatch.setattr(settings, "default_max_projects", 1)
    tenant = Tenant(name="Project Cap", slug="project-cap", settings_json={})
    db_session.add(tenant)
    db_session.flush()
    owner = User(email="owner@example.com", display_name="Owner", tenant_id=tenant.id)
    db_session.add(owner)
    db_session.commit()
    db_session.add(
        Project(
            id=uuid.uuid4(),
            name="Existing Project",
            owner_id=owner.id,
            tenant_id=tenant.id,
        )
    )
    db_session.commit()

    with pytest.raises(TenantLimitExceededError) as exc:
        ensure_tenant_project_capacity(db_session, tenant.id)

    assert exc.value.quota_key == "max_projects"


def test_project_cap_counts_legacy_projects_in_single_tenant_deployment(
    db_session,
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "deployment_max_tenants", 1)
    monkeypatch.setattr(settings, "default_max_projects", 1)
    tenant = Tenant(name="Legacy Project Cap", slug="legacy-project-cap", settings_json={})
    db_session.add(tenant)
    db_session.flush()
    owner = User(email="legacy-owner@example.com", display_name="Owner", tenant_id=tenant.id)
    db_session.add(owner)
    db_session.commit()
    db_session.add(
        Project(
            id=uuid.uuid4(),
            name="Legacy Default Project",
            owner_id=owner.id,
            tenant_id=None,
        )
    )
    db_session.commit()

    with pytest.raises(TenantLimitExceededError) as exc:
        ensure_tenant_project_capacity(db_session, tenant.id)

    assert exc.value.quota_key == "max_projects"
    assert exc.value.current == 1


def test_project_create_tenant_resolution_infers_single_tenant_when_cap_set(
    db_session,
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "deployment_max_tenants", 1)
    monkeypatch.setattr(settings, "default_max_projects", 10)
    tenant = Tenant(name="Only Project Tenant", slug="only-project-tenant", settings_json={})
    db_session.add(tenant)
    db_session.commit()

    assert resolve_project_create_tenant_id(db_session, None) == tenant.id


def test_project_create_tenant_resolution_infers_single_tenant_without_cap(
    db_session,
    monkeypatch,
) -> None:
    # A managed single-customer box with no project cap configured is
    # the fresh-provision case: a system admin (no tenant context) must
    # still get the one active tenant, not an unscoped legacy project.
    monkeypatch.setattr(settings, "deployment_max_tenants", 1)
    monkeypatch.setattr(settings, "default_max_projects", None)
    tenant = Tenant(name="Managed Tenant", slug="managed-tenant", settings_json={})
    db_session.add(tenant)
    db_session.commit()

    assert resolve_project_create_tenant_id(db_session, None) == tenant.id


def test_project_create_tenant_resolution_legacy_unscoped_without_cap_or_single_tenant(
    db_session,
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "deployment_max_tenants", None)
    monkeypatch.setattr(settings, "default_max_projects", None)
    db_session.add(Tenant(name="Tenant A", slug="tenant-a-legacy", settings_json={}))
    db_session.add(Tenant(name="Tenant B", slug="tenant-b-legacy", settings_json={}))
    db_session.commit()

    assert resolve_project_create_tenant_id(db_session, None) is None


def test_a_self_hosted_admins_next_project_joins_their_organization(
    db_session,
    monkeypatch,
) -> None:
    # What first-run setup leaves behind: the seeded default tenant, unused, and
    # the organization that owns the starter project.
    monkeypatch.setattr(settings, "deployment_max_tenants", None)
    monkeypatch.setattr(settings, "default_max_projects", None)
    organization = Tenant(name="Acme", slug="acme-self-hosted", settings_json={})
    seeded = Tenant(name="Seeded Default", slug="seeded-default", settings_json={})
    db_session.add_all([organization, seeded])
    db_session.flush()
    admin = User(email="first-admin@example.com", display_name="Admin", is_admin=True)
    db_session.add(admin)
    db_session.flush()
    db_session.add(Project(name="Starter", owner_id=admin.id, tenant_id=organization.id))
    db_session.commit()

    assert resolve_project_create_tenant_id(db_session, None) == organization.id

    db_session.add(Project(name="Elsewhere", owner_id=admin.id, tenant_id=seeded.id))
    db_session.commit()

    assert resolve_project_create_tenant_id(db_session, None) is None


def test_project_create_tenant_resolution_requires_context_for_multi_tenant_cap(
    db_session,
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "default_max_projects", 10)
    db_session.add(Tenant(name="Tenant A", slug="tenant-a", settings_json={}))
    db_session.add(Tenant(name="Tenant B", slug="tenant-b", settings_json={}))
    db_session.commit()

    with pytest.raises(TenantContextRequiredError):
        resolve_project_create_tenant_id(db_session, None)


def test_project_create_tenant_resolution_requires_single_tenant_deployment(
    db_session,
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "deployment_max_tenants", None)
    monkeypatch.setattr(settings, "default_max_projects", 10)
    db_session.add(Tenant(name="Only Active Tenant", slug="only-active-tenant", settings_json={}))
    db_session.commit()

    with pytest.raises(TenantContextRequiredError):
        resolve_project_create_tenant_id(db_session, None)


def test_project_create_tenant_resolution_ignores_suspended_tenant(
    db_session,
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "deployment_max_tenants", 1)
    monkeypatch.setattr(settings, "default_max_projects", 10)
    db_session.add(
        Tenant(
            name="Suspended Project Tenant",
            slug="suspended-project-tenant",
            status="suspended",
            settings_json={},
        )
    )
    db_session.commit()

    with pytest.raises(TenantContextRequiredError):
        resolve_project_create_tenant_id(db_session, None)


def test_tenant_project_override_wins_over_deployment_default(db_session, monkeypatch) -> None:
    monkeypatch.setattr(settings, "default_max_projects", 1)
    tenant = Tenant(
        name="Project Override",
        slug="project-override",
        settings_json={"max_projects": 2},
    )
    db_session.add(tenant)
    db_session.flush()
    owner = User(email="override@example.com", display_name="Owner", tenant_id=tenant.id)
    db_session.add(owner)
    db_session.commit()
    db_session.add(
        Project(
            id=uuid.uuid4(),
            name="Existing Project",
            owner_id=owner.id,
            tenant_id=tenant.id,
        )
    )
    db_session.commit()

    ensure_tenant_project_capacity(db_session, tenant.id)


def _users(db_session, tenant_id, count: int, *, prefix: str) -> None:
    for index in range(count):
        db_session.add(
            User(
                email=f"{prefix}{index}@example.com",
                display_name=f"{prefix}{index}",
                tenant_id=tenant_id,
                is_active=True,
            )
        )
    db_session.commit()


def test_seat_usage_reports_the_binding_cap(db_session, monkeypatch) -> None:
    others = _active_users(db_session)
    monkeypatch.setattr(settings, "deployment_max_users", None)
    tenant = Tenant(name="Seats", slug="seats", settings_json={"max_users": 5})
    db_session.add(tenant)
    db_session.commit()
    _users(db_session, tenant.id, 2, prefix="seat")
    _users(db_session, None, 3, prefix="loose")

    assert tenant_seat_usage(db_session, tenant.id) == (2, 5)
    # A deployment cap with fewer seats left binds first and counts everyone.
    monkeypatch.setattr(settings, "deployment_max_users", others + 6)
    assert tenant_seat_usage(db_session, tenant.id) == (others + 5, others + 6)


def test_seat_usage_without_caps_has_no_limit(db_session, monkeypatch) -> None:
    monkeypatch.setattr(settings, "deployment_max_users", None)
    monkeypatch.setattr(settings, "default_max_users", None)
    tenant = Tenant(name="Open", slug="open-seats", settings_json={})
    db_session.add(tenant)
    db_session.commit()
    _users(db_session, tenant.id, 1, prefix="open")
    assert tenant_seat_usage(db_session, tenant.id) == (1, None)


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (
            TenantLimitExceededError("user", "max_users", limit=1, current=1),
            "This organization is limited to 1 user, and 1 is already in use. "
            "A Lodge administrator can raise the limit.",
        ),
        (
            TenantLimitExceededError("project", "max_projects", limit=5, current=5),
            "This organization is limited to 5 projects, and 5 are already in use. "
            "A Lodge administrator can raise the limit.",
        ),
        (
            TenantLimitExceededError("tenant", "deployment_max_tenants", limit=3, current=3),
            "This Lodge installation is limited to 3 organizations, and 3 are already in use. "
            "Whoever runs it can raise the limit.",
        ),
    ],
)
def test_a_refused_addition_reads_as_a_sentence(error, message) -> None:
    assert str(error) == message


def test_a_missing_organization_never_names_the_setting() -> None:
    message = str(TenantContextRequiredError("max_projects"))
    assert "max_projects" not in message
    assert "belong to an organization" in message
