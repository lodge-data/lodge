"""The revisions route returns an operation type's policy history to its readers."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.auth.tokens import issue_token_pair
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.permissions.members import add_member
from backend.tests.conftest import _create_user

pytestmark = pytest.mark.integration

_GATED = {"requires_approval": True, "allow_auto_execute": False}
_AUTO = {"requires_approval": False, "allow_auto_execute": True}


@pytest.fixture(autouse=True)
def control_pool(app, session_factory, monkeypatch):
    monkeypatch.setattr("backend.core.db.session._control_session_factory", session_factory)


def _member_headers(db_session: Session, project: Project, *, email: str, role: str):
    member = _create_user(db_session, email=email)
    add_member(db_session, project_id=project.id, user_id=member.id, role=role)
    db_session.commit()
    return {"Authorization": f"Bearer {issue_token_pair(member).access_token}"}


def _create_operation_type(client: TestClient, project: Project) -> dict:
    entity_type = client.post(
        "/api/admin/entity-types",
        json={
            "project_id": str(project.id),
            "name": "inspection",
            "display_name": "Inspection",
            "stratum": "operational",
            "operational_config": {
                "enabled": True,
                "initial_state": "open",
                "states": [{"name": "open", "display_name": "Open"}],
            },
        },
    )
    assert entity_type.status_code == 201, entity_type.text
    created = client.post(
        "/api/ontology/operation-types",
        json={
            "project_id": str(project.id),
            "name": "close_inspection",
            "display_name": "Close inspection",
            "target_entity_type": "inspection",
            "approval_policy": _AUTO,
        },
    )
    assert created.status_code == 201, created.text
    return created.json()


def _revisions_url(operation_type_id: str, project_id: uuid.UUID) -> str:
    return f"/api/ontology/operation-types/{operation_type_id}/revisions?project_id={project_id}"


def test_viewer_reads_revisions_newest_first(
    admin_client: TestClient, db_session: Session, project: Project, admin_user
) -> None:
    operation_type = _create_operation_type(admin_client, project)
    patched = admin_client.patch(
        f"/api/ontology/operation-types/{operation_type['id']}",
        json={"approval_policy": _GATED},
    )
    assert patched.status_code == 200, patched.text
    unchanged = admin_client.patch(
        f"/api/ontology/operation-types/{operation_type['id']}",
        json={"display_name": "Close the inspection"},
    )
    assert unchanged.status_code == 200, unchanged.text

    viewer = _member_headers(db_session, project, email="viewer@test.local", role="viewer")
    admin_client.headers.pop("Authorization")
    response = admin_client.get(_revisions_url(operation_type["id"], project.id), headers=viewer)

    assert response.status_code == 200, response.text
    newest, oldest = response.json()
    assert [newest["revision"], oldest["revision"]] == [2, 1]
    assert newest["operation_type_id"] == operation_type["id"]
    assert newest["definition"]["approval_policy"]["requires_approval"] is True
    assert oldest["definition"]["approval_policy"]["requires_approval"] is False
    assert newest["created_by"] == str(admin_user.id)
    assert oldest["created_by"] == str(admin_user.id)
    assert newest["project_branch_id"] is None
    assert newest["definition_sha256"] != oldest["definition_sha256"]
    assert len(newest["definition_sha256"]) == 64


def test_revisions_are_hidden_from_non_members_and_other_projects(
    admin_client: TestClient, db_session: Session, project: Project, admin_user
) -> None:
    operation_type = _create_operation_type(admin_client, project)
    other_project = Project(
        tenant_id=project.tenant_id, name="Other project", owner_id=admin_user.id
    )
    db_session.add(other_project)
    db_session.commit()

    named_elsewhere = admin_client.get(_revisions_url(operation_type["id"], other_project.id))
    unknown = admin_client.get(_revisions_url(str(uuid.uuid4()), project.id))
    outsider = {
        "Authorization": "Bearer "
        + issue_token_pair(_create_user(db_session, email="outsider@test.local")).access_token
    }
    db_session.commit()
    admin_client.headers.pop("Authorization")
    not_a_member = admin_client.get(
        _revisions_url(operation_type["id"], project.id), headers=outsider
    )

    assert named_elsewhere.status_code == 404, named_elsewhere.text
    assert unknown.status_code == 404, unknown.text
    assert not_a_member.status_code == 404, not_a_member.text


def test_run_reads_carry_the_revision_ids(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    operation_type = _create_operation_type(admin_client, project)
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="inspection",
        canonical_name="Inspection 7",
    )
    db_session.add(target)
    db_session.commit()

    proposed = admin_client.post(
        f"/api/ontology/operation-runs?project_id={project.id}",
        json={
            "operation_type_id": operation_type["id"],
            "target_entity_id": str(target.id),
            "execute": True,
        },
    )
    assert proposed.status_code == 201, proposed.text
    [revision] = admin_client.get(_revisions_url(operation_type["id"], project.id)).json()
    runs = admin_client.get(f"/api/ontology/operation-runs?project_id={project.id}").json()

    [run] = [row for row in runs if row["id"] == proposed.json()["id"]]
    assert run["status"] == "succeeded"
    assert run["operation_type_revision_id"] == revision["id"]
    assert run["executed_operation_type_revision_id"] == revision["id"]
    assert run["function_source_sha256"] is None
