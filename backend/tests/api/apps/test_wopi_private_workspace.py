"""Collabora's cookie-free calls resolve the private workspace as its signed viewer."""

import pytest
from sqlmodel import select

from backend.core.middleware.library_context import library_destination_scope
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.role_definitions import RoleDefinition
from backend.models.projects.members import ProjectMember
from backend.tests.api.apps.test_library_my_files_api import _flush_placement
from backend.tests.api.misc.wopi_endpoint_test_helpers import (
    DOCX_BYTES_FIXTURE,
    mint,
    seed_workspace,
)
from backend.tests.support.asset_sharing_api import authenticate, member

pytestmark = pytest.mark.integration


def _private_workspace(db_session, project, owner):
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(owner.id))),
        library_destination_scope("personal"),
    ):
        workspace = seed_workspace(db_session, project)
        _flush_placement(db_session, project, owner)
    from sqlalchemy import text

    from backend.tests.support.database_roles import owner_role

    with owner_role(db_session):
        placed_owner = db_session.scalar(
            text(
                "SELECT f.owner_user_id FROM asset_folder_placements p "
                "JOIN asset_folders f ON f.id=p.folder_id "
                "WHERE p.asset_kind='document_workspace' AND p.logical_asset_id=:id"
            ),
            {"id": workspace.id},
        )
    assert placed_owner == owner.id
    return workspace


@pytest.mark.parametrize("mode", ["read", "write"])
def test_private_owner_can_open_without_browser_identity(
    client,
    db_session,
    project,
    normal_user,
    mode,
):
    member(db_session, project, normal_user, "editor")
    workspace = _private_workspace(db_session, project, normal_user)
    token = mint(workspace, normal_user, mode)
    workspace_id, user_id = workspace.id, normal_user.id
    db_session.expire_all()
    client.headers.clear()
    client.cookies.clear()
    response = client.get(f"/api/wopi/files/{workspace_id}", params={"access_token": token})
    assert response.status_code == 200, response.text
    assert response.json()["UserId"] == str(user_id)
    db_session.expire_all()
    body = client.get(f"/api/wopi/files/{workspace_id}/contents", params={"access_token": token})
    assert body.status_code == 200, body.text
    assert body.content == DOCX_BYTES_FIXTURE


@pytest.mark.parametrize("mode", ["read", "write"])
def test_private_token_still_denies_another_project_member(
    client,
    db_session,
    project,
    normal_user,
    admin_user,
    mode,
):
    member(db_session, project, normal_user, "editor")
    workspace = _private_workspace(db_session, project, admin_user)
    workspace_id = workspace.id
    token = mint(workspace, normal_user, mode)
    authenticate(client, normal_user)
    assert (
        client.post(
            f"/api/document-workspaces/{workspace_id}/edit-session",
            params={"view_only": mode == "read"},
        ).status_code
        == 404
    )
    client.headers.clear()
    client.cookies.clear()
    assert (
        client.get(f"/api/wopi/files/{workspace_id}", params={"access_token": token}).status_code
        == 404
    )


def test_metadata_only_role_cannot_open_document_content(client, db_session, project, normal_user):
    member(db_session, project, normal_user)
    role = RoleDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        key="metadata_only",
        name="Metadata only",
        capabilities=["project.read", "asset.read.metadata"],
        grants_project_read=True,
    )
    db_session.add(role)
    db_session.flush()
    membership = db_session.exec(
        select(ProjectMember).where(
            ProjectMember.project_id == project.id, ProjectMember.user_id == normal_user.id
        )
    ).one()
    membership.role_id = role.id
    db_session.add(membership)
    db_session.commit()
    workspace = seed_workspace(db_session, project)
    workspace_id = workspace.id
    token = mint(workspace, normal_user, "read")
    authenticate(client, normal_user)
    assert (
        client.post(
            f"/api/document-workspaces/{workspace_id}/edit-session", params={"view_only": True}
        ).status_code
        == 404
    )
    client.headers.clear()
    client.cookies.clear()
    for suffix in ("", "/contents"):
        assert (
            client.get(
                f"/api/wopi/files/{workspace_id}{suffix}", params={"access_token": token}
            ).status_code
            == 404
        )
