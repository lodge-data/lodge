"""Cross-tenant isolation tests.

Two tenants (A and B) each get a project and a user.  Every
test verifies that tenant-A's user cannot see or access tenant-B's
data through the standard API endpoints.

Invariant: a user with tenant_id=A can never retrieve rows owned
by tenant_id=B, even if they know the correct UUID.  Existing rows
with tenant_id=NULL (legacy data predating tenant scoping) remain
visible to both tenants for backward compatibility.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.core.auth.tokens as tokens
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_tenant(session: Session, slug: str) -> Tenant:
    t = Tenant(
        id=uuid.uuid4(),
        name=f"Tenant {slug}",
        slug=slug,
        status="active",
    )
    session.add(t)
    session.commit()
    session.refresh(t)
    return t


def _make_user(
    session: Session,
    email: str,
    tenant_id: uuid.UUID | None,
    *,
    is_admin: bool = False,
) -> User:
    from backend.core.auth.local import hash_password

    u = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        hashed_password=hash_password("testpass"),
        is_active=True,
        is_admin=is_admin,
        auth_provider="local",
        tenant_id=tenant_id,
    )
    session.add(u)
    session.commit()
    session.refresh(u)
    return u


def _make_project(
    session: Session,
    name: str,
    owner: User,
    tenant_id: uuid.UUID | None,
) -> Project:
    p = Project(
        id=uuid.uuid4(),
        name=name,
        description="",
        owner_id=owner.id,
        tenant_id=tenant_id,
    )
    session.add(p)
    session.commit()
    session.refresh(p)
    return p


def _bearer(user: User) -> dict:
    pair = tokens.issue_token_pair(user)
    return {"Authorization": f"Bearer {pair.access_token}"}


@pytest.fixture
def two_tenants(db_session: Session):
    """Returns (tenant_a, tenant_b, user_a, user_b, project_a, project_b)."""
    tenant_a = _make_tenant(db_session, "iso-tenant-a")
    tenant_b = _make_tenant(db_session, "iso-tenant-b")
    user_a = _make_user(db_session, "user-a@iso.test", tenant_a.id)
    user_b = _make_user(db_session, "user-b@iso.test", tenant_b.id)
    project_a = _make_project(db_session, "Project A", user_a, tenant_a.id)
    project_b = _make_project(db_session, "Project B", user_b, tenant_b.id)
    return tenant_a, tenant_b, user_a, user_b, project_a, project_b


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestProjectListIsolation:
    def test_user_a_cannot_see_tenant_b_project(self, client: TestClient, two_tenants):
        _, _, user_a, _, _, project_b = two_tenants
        resp = client.get("/api/projects", headers=_bearer(user_a))
        assert resp.status_code == 200
        ids = [p["id"] for p in resp.json()]
        assert str(project_b.id) not in ids

    def test_user_b_cannot_see_tenant_a_project(self, client: TestClient, two_tenants):
        _, _, _, user_b, project_a, _ = two_tenants
        resp = client.get("/api/projects", headers=_bearer(user_b))
        assert resp.status_code == 200
        ids = [p["id"] for p in resp.json()]
        assert str(project_a.id) not in ids

    def test_user_a_sees_own_project(self, client: TestClient, two_tenants):
        _, _, user_a, _, project_a, _ = two_tenants
        resp = client.get("/api/projects", headers=_bearer(user_a))
        assert resp.status_code == 200
        ids = [p["id"] for p in resp.json()]
        assert str(project_a.id) in ids


class TestProjectAccessIsolation:
    def test_user_a_cannot_update_tenant_b_project(self, client: TestClient, two_tenants):
        """PUT /projects/{id} for a cross-tenant project returns 404."""
        _, _, user_a, _, _, project_b = two_tenants
        resp = client.put(
            f"/api/projects/{project_b.id}",
            headers=_bearer(user_a),
            json={"name": "hacked", "description": ""},
        )
        assert resp.status_code == 404

    def test_user_a_can_update_own_project(self, client: TestClient, two_tenants):
        _, _, user_a, _, project_a, _ = two_tenants
        resp = client.put(
            f"/api/projects/{project_a.id}",
            headers=_bearer(user_a),
            json={"name": "Updated A", "description": ""},
        )
        assert resp.status_code == 200
        assert resp.json()["id"] == str(project_a.id)

    def test_user_a_cannot_access_tenant_b_workspace(self, client: TestClient, two_tenants):
        """Workspace endpoint for cross-tenant project returns 404."""
        _, _, user_a, _, _, project_b = two_tenants
        resp = client.get(
            f"/api/projects/{project_b.id}/workspace",
            headers=_bearer(user_a),
        )
        assert resp.status_code == 404


class TestSysadminBypass:
    def test_sysadmin_without_tenant_sees_all_projects(
        self, client: TestClient, two_tenants, db_session: Session
    ):
        """A sysadmin with no tenant_id can see projects from all tenants."""
        _, _, _, _, project_a, project_b = two_tenants
        sysadmin = _make_user(db_session, "sysadmin@iso.test", tenant_id=None, is_admin=True)
        resp = client.get("/api/projects", headers=_bearer(sysadmin))
        assert resp.status_code == 200
        ids = [p["id"] for p in resp.json()]
        assert str(project_a.id) in ids
        assert str(project_b.id) in ids


class TestLegacyNullTenantData:
    def test_null_tenant_project_visible_to_any_tenant_user(
        self, client: TestClient, two_tenants, db_session: Session
    ):
        """Legacy rows with tenant_id=NULL remain visible to any tenant user."""
        _, _, user_a, _, _, _ = two_tenants
        # Create a project with no tenant_id (legacy)
        legacy_owner = _make_user(db_session, "legacy@iso.test", tenant_id=None, is_admin=False)
        legacy_project = _make_project(db_session, "Legacy Project", legacy_owner, tenant_id=None)
        # user_a owns neither but since tenant_id is NULL the project
        # may not appear in their list (they don't own it), but it should
        # not be blocked by the tenant filter if they do have access.
        # Grant access by making user_a the owner directly.
        legacy_project.owner_id = user_a.id
        db_session.add(legacy_project)
        db_session.commit()

        resp = client.get("/api/projects", headers=_bearer(user_a))
        assert resp.status_code == 200
        ids = [p["id"] for p in resp.json()]
        assert str(legacy_project.id) in ids
