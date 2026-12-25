"""Project access surface drift guards.

These tests protect the role contract across the primary project
surfaces. Normal project membership must mean the same thing
everywhere: direct membership and group-inherited membership both
produce workspace access, while project governance remains admin-only.
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.workspaces.network import NetworkWorkspace
from backend.modules.permissions import add_member
from backend.modules.permissions.groups import add_group_member, create_group, grant_group_role
from backend.tests.api.apps.project_workspace_test_helpers import seed_workspace_assets


def _project_ids(client: TestClient) -> set[str]:
    response = client.get("/api/projects")
    assert response.status_code == 200, response.text
    return {row["id"] for row in response.json()}


def _project_row(client: TestClient, project: Project) -> dict:
    response = client.get("/api/projects")
    assert response.status_code == 200, response.text
    return next(row for row in response.json() if row["id"] == str(project.id))


def _assert_member_read_surfaces(client: TestClient, project: Project) -> None:
    assert str(project.id) in _project_ids(client)
    assert _project_row(client, project)["role"] == "member"

    workspace = client.get(f"/api/projects/{project.id}/workspace")
    assert workspace.status_code == 200, workspace.text
    assert workspace.json()["project_id"] == str(project.id)

    activity = client.get(f"/api/projects/{project.id}/activity")
    assert activity.status_code == 200, activity.text


def _assert_member_governance_surfaces_denied(client: TestClient, project: Project) -> None:
    members = client.get(f"/api/projects/{project.id}/members")
    assert members.status_code == 404

    lookup = client.get(
        f"/api/projects/{project.id}/members/user-lookup",
        params={"search": "admin"},
    )
    assert lookup.status_code == 404

    update = client.put(
        f"/api/projects/{project.id}",
        json={"name": "viewer rename attempt", "description": None},
    )
    assert update.status_code == 404


def _assert_member_can_read_but_not_create_network_workspace(
    client: TestClient,
    project: Project,
    workspace: NetworkWorkspace,
) -> None:
    detail = client.get(f"/api/network/workspaces/{workspace.id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["project_id"] == str(project.id)

    listing = client.get(f"/api/network/workspaces?project_id={project.id}")
    assert listing.status_code == 200, listing.text
    assert str(workspace.id) in {row["id"] for row in listing.json()}

    create = client.post(
        "/api/network/workspaces",
        json={
            "project_id": str(project.id),
            "name": "member-created workspace",
            "source_type": "entities",
        },
    )
    assert create.status_code == 404, create.text


def _seed_network_workspace(db_session: Session, project: Project) -> NetworkWorkspace:
    workspace = NetworkWorkspace(
        project_id=project.id,
        name="Contract network workspace",
        source_type="entities",
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    return workspace


def test_direct_member_can_use_project_but_not_manage_it(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    seed_workspace_assets(db_session, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
    )
    network_workspace = _seed_network_workspace(db_session, project)
    db_session.commit()

    _assert_member_read_surfaces(user_client, project)
    _assert_member_can_read_but_not_create_network_workspace(
        user_client, project, network_workspace
    )
    _assert_member_governance_surfaces_denied(user_client, project)


def test_group_inherited_member_can_use_project_but_not_manage_it(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    normal_user: User,
) -> None:
    seed_workspace_assets(db_session, project)
    group = create_group(
        db_session,
        name="Contract Viewers",
        description="Contract fixture group",
        created_by=admin_user.id,
    )
    add_group_member(
        db_session,
        group_id=group.id,
        user_id=normal_user.id,
        added_by=admin_user.id,
    )
    grant_group_role(
        db_session,
        project_id=project.id,
        group_id=group.id,
        role="viewer",
        added_by=admin_user.id,
    )
    db_session.commit()

    _assert_member_read_surfaces(user_client, project)
    _assert_member_governance_surfaces_denied(user_client, project)


def test_user_without_project_role_cannot_see_project_surfaces(
    user_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    seed_workspace_assets(db_session, project)

    assert str(project.id) not in _project_ids(user_client)
    assert user_client.get(f"/api/projects/{project.id}/workspace").status_code == 404
    assert user_client.get(f"/api/projects/{project.id}/activity").status_code == 404
    assert user_client.get(f"/api/projects/{project.id}/members").status_code == 404
