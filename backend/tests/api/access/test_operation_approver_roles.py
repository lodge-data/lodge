"""The action editor and action view list only roles in the authorized
project's boundary, and reading them needs only project read access to
operation types -- not the write capability the editor's save button uses."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.auth.tokens import issue_token_pair
from backend.core.authz.capabilities import KNOWN_CAPABILITIES
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.permissions import role_definitions
from backend.modules.permissions.members import add_member, add_member_with_role_id
from backend.tests.conftest import _create_user

pytestmark = pytest.mark.integration
URL = "/api/ontology/operation-approver-roles"


@pytest.fixture(autouse=True)
def control_pool(app, session_factory, monkeypatch):
    # Initial router imports initialize the production control pool. Rebind it
    # after app construction so real authentication reads the isolated test DB.
    monkeypatch.setattr("backend.core.db.session._control_session_factory", session_factory)


def test_reader_can_list_applicable_roles_without_member_administration(
    client: TestClient, db_session: Session, project: Project
) -> None:
    other_project = Project(
        name="Other project", tenant_id=project.tenant_id, owner_id=project.owner_id
    )
    other_tenant = Tenant(name="Other tenant", slug="other-approver-tenant")
    db_session.add_all([other_project, other_tenant])
    db_session.flush()

    def role(key, *, tenant_id=project.tenant_id, project_id=None, scope="project"):
        return role_definitions.create_role(
            db_session,
            tenant_id=tenant_id,
            project_id=project_id,
            scope=scope,
            key=key,
            name=key.replace("_", " ").title(),
            capabilities=["project.read", "operation.type.read"],
            actor_capabilities=KNOWN_CAPABILITIES,
        )

    author_role = role("action_reader", project_id=project.id)
    shared_role = role("shared_reviewer")
    tenant_role = role("tenant_reviewer", scope="tenant")
    foreign_project_role = role("foreign_project", project_id=other_project.id)
    foreign_tenant_role = role("foreign_tenant", tenant_id=other_tenant.id)
    author = _create_user(db_session, email="action-author@test.local")
    add_member_with_role_id(
        db_session, project_id=project.id, user_id=author.id, role_id=author_role.id
    )
    db_session.commit()
    headers = {"Authorization": f"Bearer {issue_token_pair(author).access_token}"}

    response = client.get(URL, params={"project_id": str(project.id)}, headers=headers)
    assert response.status_code == 200, response.text
    by_id = {item["id"]: item for item in response.json()}
    for allowed in (author_role, shared_role, tenant_role):
        assert by_id[str(allowed.id)] == {
            "id": str(allowed.id),
            "key": allowed.key,
            "name": allowed.name,
            "scope": allowed.scope,
            "project_id": str(allowed.project_id) if allowed.project_id else None,
        }
    for forbidden in (foreign_project_role, foreign_tenant_role):
        assert str(forbidden.id) not in by_id
    for inaccessible in (other_project.id, uuid.uuid4()):
        assert (
            client.get(URL, params={"project_id": str(inaccessible)}, headers=headers).status_code
            == 404
        )


def test_project_viewer_can_read_approver_role_choices(
    client: TestClient, db_session: Session, project: Project
) -> None:
    """A plain project viewer -- an analyst or reviewer with no write
    capability -- can read the approval policy's role choices, because
    understanding who may approve an action is part of reading the action."""
    viewer = _create_user(db_session, email="action-viewer@test.local")
    add_member(db_session, project_id=project.id, user_id=viewer.id, role="viewer")
    db_session.commit()
    response = client.get(
        URL,
        params={"project_id": str(project.id)},
        headers={"Authorization": f"Bearer {issue_token_pair(viewer).access_token}"},
    )
    assert response.status_code == 200, response.text


def test_role_choices_require_project_access(
    client: TestClient, db_session: Session, project: Project
) -> None:
    outsider = _create_user(db_session, email="action-outsider@test.local")
    db_session.commit()
    response = client.get(
        URL,
        params={"project_id": str(project.id)},
        headers={"Authorization": f"Bearer {issue_token_pair(outsider).access_token}"},
    )
    assert response.status_code == 404
    assert client.get(URL, params={"project_id": str(project.id)}).status_code == 401
