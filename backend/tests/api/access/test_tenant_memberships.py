"""Exercise the real JWT, membership, project and role boundaries together."""

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.auth.tokens import issue_token_pair
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import TenantMembership, User
from backend.models.projects.projects import Project
from backend.modules.permissions.tenant_roles import grant_tenant_role, resolve_tenant_capabilities
from backend.tests.api.access.test_admin_users_tenant_binding import (
    _make_tenant,
    _tenant_admin_client,
)

pytestmark = pytest.mark.integration


def test_memberships(client: TestClient, db_session: Session) -> None:
    a = _make_tenant(db_session, "Home")
    b = _make_tenant(db_session, "Second")
    person = User(email="shared@example.org", display_name="Shared", tenant_id=a.id, is_admin=True)
    db_session.add(person)
    db_session.commit()
    from backend.enterprise.tenants.domains import add_domain

    domain = "second.membership-example.com"
    add_domain(db_session, tenant_id=b.id, domain=domain, verified=True)
    first = Project(name="First", owner_id=person.id, tenant_id=a.id)
    second = Project(name="Second", owner_id=person.id, tenant_id=b.id)
    db_session.add_all([first, second])
    db_session.commit()
    _tenant_admin_client(client, db_session, b.id)
    # Regular tenant admins cannot unilaterally attach another org's user
    # (prevents cross-tenant user enumeration and home-org admin lockout).
    refused = client.post(
        "/api/admin/users", json={"email": person.email, "display_name": "Ignored"}
    )
    assert refused.status_code == 409, refused.text
    sys_admin = User(email="sysadmin@example.org", display_name="Sys", is_admin=True)
    db_session.add(sys_admin)
    db_session.commit()
    client.headers.update({"Authorization": f"Bearer {issue_token_pair(sys_admin).access_token}"})
    invited = client.post(
        "/api/admin/users",
        json={"email": person.email, "display_name": "Ignored", "tenant_id": str(b.id)},
    )
    assert invited.status_code == 201, invited.text
    assert invited.json()["password_setup_path"] is None
    assert invited.json()["id"] == str(person.id)
    assert not invited.json()["is_admin"]
    assert person.tenant_id == a.id and person.display_name == "Shared"
    _tenant_admin_client(client, db_session, a.id)
    assert client.post(f"/api/admin/users/{person.id}/password-setup-link").status_code == 403
    role = RoleDefinition(
        name="Reader",
        key="reader",
        scope="tenant",
        tenant_id=b.id,
        capabilities=["tenant.user.read"],
    )
    db_session.add(role)
    db_session.flush()
    grant_tenant_role(
        db_session, tenant_id=b.id, user_id=person.id, role_id=role.id, principal_kind="user"
    )
    db_session.commit()
    client.headers.update({"Authorization": f"Bearer {issue_token_pair(person).access_token}"})
    headers = {"X-Tenant-Id": str(b.id)}
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    assert me.json()["organizations"] == {str(a.id): a.name, str(b.id): b.name}
    assert not me.json()["is_admin"]
    assert client.get("/api/auth/me").json()["is_admin"]
    assert client.get("/api/auth/me", headers={"Host": domain}).json()["tenant_id"] == str(b.id)
    assert (
        client.get("/api/auth/me", headers={"Host": domain, "X-Tenant-Id": str(a.id)}).status_code
        == 403
    )
    client.cookies.set(f"lodge_org_{person.id}", str(b.id))
    assert client.get("/api/auth/me").json()["tenant_id"] == str(b.id)
    assert client.get("/api/auth/me/admin-access", headers=headers).json()[
        "tenant_capabilities"
    ] == ["tenant.user.read"]
    assert client.get("/api/auth/me/projects", headers=headers).json() == [
        {"name": "Second", "id": str(second.id)}
    ]
    assert client.get(f"/api/projects/{first.id}/members", headers=headers).status_code == 404
    assert client.get(f"/api/projects/{second.id}/members", headers=headers).status_code == 200
    created_conv = client.post(
        "/api/research/conversations",
        json={"project_id": str(second.id)},
        headers=headers,
    )
    assert created_conv.status_code == 200, created_conv.text
    listed_convs = client.get(
        f"/api/research/conversations?project_id={second.id}",
        headers=headers,
    )
    assert listed_convs.status_code == 200, listed_convs.text
    assert [row["id"] for row in listed_convs.json()] == [created_conv.json()["id"]]
    membership = db_session.exec(
        select(TenantMembership).where(
            TenantMembership.user_id == person.id, TenantMembership.tenant_id == b.id
        )
    ).one()
    membership.is_active = False
    db_session.add(membership)
    db_session.commit()
    assert client.get("/api/auth/me", headers=headers).status_code == 403
    assert client.get("/api/auth/me/projects").status_code == 403
    assert client.get("/api/auth/me").json()["tenant_id"] == str(a.id)
    assert not resolve_tenant_capabilities(db_session, tenant_id=b.id, user_id=person.id)


def test_foreign_project_candidate(client: TestClient, db_session: Session) -> None:
    a = _make_tenant(db_session, "Source")
    b = _make_tenant(db_session, "Destination")
    foreign = User(email="foreign@example.org", display_name="Foreign", tenant_id=a.id)
    owner = User(email="owner@example.org", display_name="Owner", tenant_id=b.id)
    db_session.add_all([owner, foreign])
    db_session.commit()
    project = Project(name="Destination", tenant_id=b.id, owner_id=owner.id)
    db_session.add(project)
    db_session.commit()
    _tenant_admin_client(client, db_session, b.id)
    path = f"/api/projects/{project.id}/members"
    assert client.get(path + "/user-lookup?search=foreign").json() == []
    assert client.post(path, json={"user_id": str(foreign.id), "role": "admin"}).status_code == 404
