"""A held branch must not hide its own control page after a reload."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def test_held_branch_catalog_read_keeps_authorization_and_write_guards(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Held catalog branch",
        status="merging",
    )
    db_session.add(branch)
    db_session.commit()
    headers = {"X-Lodge-Branch-Id": str(branch.id)}
    path = "/api/admin/pipelines/branches"
    response = admin_client.get(path, params={"project_id": str(project.id)}, headers=headers)
    assert response.status_code == 200, response.text
    assert any(row["id"] == str(branch.id) for row in response.json())
    assert (
        admin_client.get(
            path, params={"project_id": str(uuid.uuid4())}, headers=headers
        ).status_code
        == 404
    )
    assert (
        admin_client.post(
            path, json={"project_id": str(project.id), "name": "Not allowed"}, headers=headers
        ).status_code
        == 409
    )
    assert (
        admin_client.get(f"/api/projects/{project.id}/entities", headers=headers).status_code == 409
    )
