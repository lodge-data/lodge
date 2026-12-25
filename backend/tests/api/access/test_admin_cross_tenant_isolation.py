"""End-to-end proof that a tenant-scoped admin cannot cross tenants.

`require_admin` accepts a tenant-scoped admin (`is_admin=True` with a home
`tenant_id`, which onboarding creates for every tenant). These tests exercise
the two halves of the fix at the HTTP layer with a real tenant-admin token:

- Operator-only surfaces (the tenant registry) now require a system admin, so
  a tenant admin is 403'd outright.
- Tenant self-service surfaces stay open to the tenant admin but confine row
  access to their own tenant, so another tenant's user is a 404.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.auth.local import hash_password
from backend.core.auth.tokens import issue_token_pair
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant

pytestmark = [pytest.mark.integration, pytest.mark.tenant_isolation]

TENANT_A = uuid.UUID("aaaaaaaa-1111-4000-8000-000000000001")
TENANT_B = uuid.UUID("bbbbbbbb-2222-4000-8000-000000000001")


@pytest.fixture(autouse=True)
def active_tenants(db_session: Session) -> None:
    db_session.add(Tenant(id=TENANT_A, name="Tenant A", slug="tenant-a"))
    db_session.add(Tenant(id=TENANT_B, name="Tenant B", slug="tenant-b"))
    db_session.commit()


def _user(session: Session, *, email: str, tenant_id: uuid.UUID, is_admin: bool) -> User:
    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        hashed_password=hash_password("test-password-1234"),
        is_admin=is_admin,
        is_active=True,
        tenant_id=tenant_id,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _bearer(client: TestClient, user: User) -> TestClient:
    client.headers.update({"Authorization": f"Bearer {issue_token_pair(user).access_token}"})
    return client


def test_tenant_admin_cannot_read_other_tenant_user(
    client: TestClient, db_session: Session
) -> None:
    tenant_a_admin = _user(db_session, email="a-admin@t.local", tenant_id=TENANT_A, is_admin=True)
    tenant_b_user = _user(db_session, email="b-user@t.local", tenant_id=TENANT_B, is_admin=False)
    _bearer(client, tenant_a_admin)

    # Own-tenant self is visible.
    own = client.get(f"/api/admin/users/{tenant_a_admin.id}")
    assert own.status_code == 200

    # Another tenant's user is not found (no existence leak, no takeover path).
    other = client.get(f"/api/admin/users/{tenant_b_user.id}")
    assert other.status_code == 404


def test_tenant_admin_cannot_mint_password_link_for_other_tenant(
    client: TestClient, db_session: Session
) -> None:
    tenant_a_admin = _user(db_session, email="a-admin2@t.local", tenant_id=TENANT_A, is_admin=True)
    tenant_b_user = _user(db_session, email="b-user2@t.local", tenant_id=TENANT_B, is_admin=False)
    _bearer(client, tenant_a_admin)

    res = client.post(f"/api/admin/users/{tenant_b_user.id}/password-setup-link")
    assert res.status_code == 404


def test_tenant_admin_user_list_is_scoped_to_own_tenant(
    client: TestClient, db_session: Session
) -> None:
    tenant_a_admin = _user(db_session, email="a-admin3@t.local", tenant_id=TENANT_A, is_admin=True)
    tenant_b_user = _user(db_session, email="b-user3@t.local", tenant_id=TENANT_B, is_admin=False)
    _bearer(client, tenant_a_admin)

    res = client.get("/api/admin/users")
    assert res.status_code == 200
    emails = {u["email"] for u in res.json()["users"]}
    assert "a-admin3@t.local" in emails
    assert tenant_b_user.email not in emails


def test_tenant_admin_project_list_is_scoped_to_own_tenant(
    client: TestClient, db_session: Session
) -> None:
    tenant_a_admin = _user(
        db_session, email="a-admin-projects@t.local", tenant_id=TENANT_A, is_admin=True
    )
    tenant_b_admin = _user(
        db_session, email="b-admin-projects@t.local", tenant_id=TENANT_B, is_admin=True
    )
    own_project = Project(
        id=uuid.uuid4(),
        tenant_id=TENANT_A,
        name="Tenant A Project",
        owner_id=tenant_a_admin.id,
    )
    other_project = Project(
        id=uuid.uuid4(),
        tenant_id=TENANT_B,
        name="Tenant B Project",
        owner_id=tenant_b_admin.id,
    )
    db_session.add(own_project)
    db_session.add(other_project)
    db_session.commit()
    _bearer(client, tenant_a_admin)

    res = client.get("/api/admin/projects")

    assert res.status_code == 200
    project_ids = {row["id"] for row in res.json()}
    assert str(own_project.id) in project_ids
    assert str(other_project.id) not in project_ids


def test_tenant_admin_is_forbidden_from_operator_only_tenant_registry(
    client: TestClient, db_session: Session
) -> None:
    tenant_a_admin = _user(db_session, email="a-admin4@t.local", tenant_id=TENANT_A, is_admin=True)
    _bearer(client, tenant_a_admin)

    # The tenant registry is system-admin only; a tenant admin is 403'd.
    res = client.get("/api/admin/tenants")
    assert res.status_code == 403
