"""Administrative API for tenant-defined capability roles."""

from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.authz.capabilities import KNOWN_CAPABILITIES
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.permissions import role_definitions, tenant_roles

_ROLES = "/api/admin/roles"


def test_custom_role_lifecycle(admin_client: TestClient) -> None:
    created = admin_client.post(
        _ROLES,
        json={
            "key": "case_reviewer",
            "name": "Case reviewer",
            "description": "Reviews case evidence",
            "scope": "project",
            "capabilities": ["project.read", "asset.read.metadata"],
        },
    )
    assert created.status_code == 201, created.text
    role = created.json()
    assert role["builtin"] is False
    assert role["capabilities"] == ["asset.read.metadata", "project.read"]

    listed = admin_client.get(_ROLES)
    assert listed.status_code == 200, listed.text
    assert any(item["id"] == role["id"] for item in listed.json()["roles"])
    assert any(item["name"] == "project.read" for item in listed.json()["capabilities"])

    updated = admin_client.patch(
        f"{_ROLES}/{role['id']}",
        json={"name": "Senior case reviewer", "capabilities": ["project.read"]},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "Senior case reviewer"
    assert updated.json()["capabilities"] == ["project.read"]

    removed = admin_client.delete(f"{_ROLES}/{role['id']}")
    assert removed.status_code == 200, removed.text
    assert removed.json() == {"removed": True}


def test_project_role_cannot_hold_tenant_authority(admin_client: TestClient) -> None:
    response = admin_client.post(
        _ROLES,
        json={
            "key": "tenant_escape",
            "name": "Tenant escape",
            "scope": "project",
            "capabilities": ["tenant.user.manage"],
        },
    )

    assert response.status_code == 400
    assert "project-scoped role cannot hold tenant capabilities" in response.json()["detail"]


def test_tenant_role_cannot_be_confined_to_a_project(
    admin_client: TestClient, project: Project
) -> None:
    response = admin_client.post(
        _ROLES,
        headers={"X-Tenant-ID": str(project.tenant_id)},
        json={
            "key": "invalid_tenant_engagement",
            "name": "Invalid tenant engagement",
            "scope": "tenant",
            "project_id": str(project.id),
            "capabilities": ["tenant.user.read"],
        },
    )

    assert response.status_code == 400
    assert "tenant-scoped role cannot belong to one project" in response.json()["detail"]


def test_duplicate_role_key_is_a_conflict(admin_client: TestClient) -> None:
    body = {
        "key": "duplicate_key",
        "name": "First",
        "scope": "project",
        "capabilities": ["project.read"],
    }
    assert admin_client.post(_ROLES, json=body).status_code == 201

    response = admin_client.post(_ROLES, json={**body, "name": "Second"})

    assert response.status_code == 409


def test_built_in_role_is_immutable(admin_client: TestClient) -> None:
    listed = admin_client.get(_ROLES)
    assert listed.status_code == 200, listed.text
    builtin = next(role for role in listed.json()["roles"] if role["builtin"])

    response = admin_client.patch(
        f"{_ROLES}/{builtin['id']}",
        json={"name": "Changed"},
    )

    assert response.status_code == 400
    assert "built in" in response.json()["detail"]


def test_catalog_lists_reserved_capabilities_as_reserved(
    admin_client: TestClient,
) -> None:
    """A built-in role's whole definition renders, reserved authority included.

    The built-in tenant administrator carries ``tenant.administer``, which no
    custom role may hold. The catalog still lists it, flagged, so the role
    viewer can show it and the editor can refuse to offer it.
    """
    listed = admin_client.get(_ROLES, params={"scope": "tenant"})
    assert listed.status_code == 200, listed.text
    catalog = {item["name"]: item for item in listed.json()["capabilities"]}

    assert catalog["tenant.administer"]["reserved"] is True
    assert catalog["tenant.user.read"]["reserved"] is False

    project_catalog = admin_client.get(_ROLES, params={"scope": "project"})
    assert project_catalog.status_code == 200, project_catalog.text
    assert all(item["scope"] == "project" for item in project_catalog.json()["capabilities"])


def test_tenant_role_grant_lifecycle(admin_client: TestClient, admin_user: User) -> None:
    created = admin_client.post(
        _ROLES,
        json={
            "key": "user_operator",
            "name": "User operator",
            "scope": "tenant",
            "capabilities": ["tenant.user.read"],
        },
    )
    assert created.status_code == 201, created.text
    role_id = created.json()["id"]

    granted = admin_client.post(
        f"{_ROLES}/{role_id}/grants",
        json={"user_id": str(admin_user.id)},
    )
    assert granted.status_code == 201, granted.text

    listed = admin_client.get(f"{_ROLES}/{role_id}/grants")
    assert listed.status_code == 200, listed.text
    assert listed.json()["grants"] == [granted.json()]

    revoked = admin_client.delete(
        f"{_ROLES}/{role_id}/grants", params={"user_id": str(admin_user.id)}
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json() == {"removed": True}


def test_role_manager_cannot_grant_a_role_above_its_ceiling(
    user_client: TestClient,
    normal_user: User,
    db_session: Session,
) -> None:
    manager = role_definitions.create_role(
        db_session,
        tenant_id=None,
        key="role_manager",
        name="Role manager",
        scope="tenant",
        capabilities=["tenant.user.read", "tenant.user.manage"],
        actor_capabilities=KNOWN_CAPABILITIES,
    )
    privileged = role_definitions.create_role(
        db_session,
        tenant_id=None,
        key="security_operator",
        name="Security operator",
        scope="tenant",
        capabilities=["tenant.settings.write"],
        actor_capabilities=KNOWN_CAPABILITIES,
    )
    tenant_roles.grant_tenant_role(
        db_session,
        tenant_id=None,
        role_id=manager.id,
        user_id=normal_user.id,
        principal_kind="user",
    )
    db_session.commit()

    response = user_client.post(
        f"{_ROLES}/{privileged.id}/grants",
        json={"user_id": str(normal_user.id)},
    )

    assert response.status_code == 403
    assert "cannot grant capabilities" in response.json()["detail"]
