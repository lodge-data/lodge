"""A project-scoped API key must not reach the tenant administration surface.

``get_current_user`` suppresses ``is_admin`` for a key that carries a project
allowlist, and says why: "Suppressing the flag here confines the key at principal
resolution, which is the only place that covers every route at once."

That worked while ``require_admin`` read the boolean and nothing else. When those
281 gates became ``require_tenant_capability``, a second door appeared: the
capability check falls through to resolving a tenant GRANT, and the grant is keyed
on the owning ``users.id``. Migration 0446 gave every tenant admin
``tenant_admin``, which holds every tenant capability — so a one-project key handed
to a contractor would have read the whole admin surface, including the user roster
and the SSO configuration.

These tests fail without the ``granted_project_ids`` check in
``caller_tenant_capabilities``. The admin route population baseline cannot catch
this class: it models two principal classes and neither is an API key.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def _seed_tenant_admin_grant(db_session: Session, owner: User) -> None:
    """Give the owner the built-in tenant role in fresh or migrated test databases."""
    from backend.models.access.role_definitions import RoleDefinition
    from backend.models.access.tenant_role_grants import TenantRoleGrant

    role = db_session.exec(
        select(RoleDefinition)
        .where(col(RoleDefinition.tenant_id) == owner.tenant_id)
        .where(col(RoleDefinition.project_id).is_(None))
        .where(RoleDefinition.key == "tenant_admin")
    ).first()
    if role is None:
        role = RoleDefinition(
            tenant_id=owner.tenant_id,
            project_id=None,
            scope="tenant",
            key="tenant_admin",
            name="Tenant admin",
            description="Administer the tenant.",
            capabilities=[],
            builtin=True,
            public_label="admin",
            grants_project_read=False,
        )
        db_session.add(role)
        db_session.flush()
    grant = db_session.exec(
        select(TenantRoleGrant)
        .where(col(TenantRoleGrant.user_id) == owner.id)
        .where(TenantRoleGrant.role_id == role.id)
    ).first()
    if grant is None:
        db_session.add(
            TenantRoleGrant(
                tenant_id=owner.tenant_id,
                user_id=owner.id,
                group_id=None,
                role_id=role.id,
            )
        )
    db_session.commit()


def _scoped_key(db_session: Session, owner: User, project_ids: list[uuid.UUID] | None) -> str:
    from backend.modules.api_keys.service import issue_api_key

    issued = issue_api_key(
        db_session,
        name=f"k-{uuid.uuid4().hex[:8]}",
        created_by=owner.id,
        user_id=owner.id,
        tenant_id=owner.tenant_id,
        project_ids=project_ids,
        # The published project listing requires read:projects; the escalation
        # under test must be refused even with it.
        scopes=["read:projects"],
    )
    db_session.commit()
    return issued.plaintext


def test_a_project_scoped_key_of_an_admin_cannot_read_the_tenant_admin_surface(
    client: TestClient,
    db_session: Session,
    admin_user: User,
    project: Project,
) -> None:
    """The escalation. GET is allowed for scoped keys, so nothing else stops it."""
    _seed_tenant_admin_grant(db_session, admin_user)
    token = _scoped_key(db_session, admin_user, [project.id])

    response = client.get(
        "/api/admin/users",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code in (401, 403, 404), (
        "a project-scoped key reached the tenant user roster: "
        f"{response.status_code} {response.text[:200]}"
    )


def test_an_unscoped_key_of_an_admin_is_not_confined_but_reaches_no_admin_surface(
    client: TestClient,
    db_session: Session,
    admin_user: User,
    project: Project,
) -> None:
    """The control: without this, a fix that broke ALL key auth would look correct.

    An unscoped key carries the owner's authority over published operations. The
    tenant roster is not one of them, for any key.
    """
    _seed_tenant_admin_grant(db_session, admin_user)
    token = _scoped_key(db_session, admin_user, None)
    headers = {"Authorization": f"Bearer {token}"}

    projects = client.get("/api/projects", headers=headers)
    assert projects.status_code == 200, projects.text
    assert str(project.id) in {row["id"] for row in projects.json()}

    roster = client.get("/api/admin/users", headers=headers)
    assert roster.status_code == 403
    assert roster.json() == {"detail": "This operation is not available to API keys."}


def test_the_scoped_key_still_reaches_its_own_project(
    client: TestClient,
    db_session: Session,
    admin_user: User,
    project: Project,
) -> None:
    """Second control: the confinement must not have become a total lockout."""
    token = _scoped_key(db_session, admin_user, [project.id])

    response = client.get(
        "/api/projects",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200, response.text
    # And it sees exactly its allowlisted project, which is the confinement
    # working in the direction it is supposed to.
    assert [row["id"] for row in response.json()] == [str(project.id)]
