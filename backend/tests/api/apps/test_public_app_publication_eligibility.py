"""Public links must open the source app without borrowing its owner's access."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.workspaces.app_publications import PublicAppBundle, PublicAppPublication
from backend.models.workspaces.public_app_access import PublicAppAccessPolicy
from backend.tests.api.access.test_public_app_organization_access import _credential
from backend.tests.api.apps.test_library_my_files_api import _flush_placement
from backend.tests.api.modeling.test_public_app_serving import _THEME, _app_workspace, _publish

pytestmark = pytest.mark.integration


def _private_app(publisher: TestClient, session: Session, project: Project, creator: User):
    publisher.headers["X-Tenant-Id"] = str(project.tenant_id)
    workspace = _app_workspace(publisher, project)
    _flush_placement(session, project, creator)
    personal = publisher.get(f"/api/projects/{project.id}/library/my-files")
    assert personal.status_code == 200, personal.text
    children = publisher.get(
        f"/api/projects/{project.id}/library/folders/{personal.json()['id']}/children"
    )
    assert workspace["id"] in {row["id"] for row in children.json()["items"]}
    # Creating an app also returns findings about its source; reopening it does not.
    saved = publisher.get(f"/api/app-workspaces/{workspace['id']}")
    assert saved.status_code == 200, saved.text
    return saved.json(), personal.json()["id"]


def _publish_request(publisher: TestClient, workspace: dict):
    return publisher.post(
        f"/api/app-workspaces/{workspace['id']}/publication",
        json={
            "revision": workspace["revision"],
            "javascript": "export default 1;",
            "theme": _THEME,
        },
    )


def _move_to_library(publisher: TestClient, project: Project, workspace: dict, personal_id: str):
    library = f"/api/projects/{project.id}/library"
    root = publisher.get(f"{library}/folders/root")
    assert root.status_code == 200, root.text
    move = {
        "items": [{"type": "app_workspace", "id": workspace["id"]}],
        "destination_id": root.json()["id"],
    }
    preview = publisher.post(f"{library}/move/preview", json=move)
    assert preview.status_code == 200, preview.text
    assert preview.json()["leaving_my_files_count"] == 1
    moved = publisher.post(
        f"{library}/move", json={**move, "confirmation_token": preview.json()["confirmation_token"]}
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["moved"][0]["from_folder_id"] == personal_id


def test_private_app_refuses_public_link_without_creating_publication_or_policy(
    publisher: TestClient, db_session: Session, project: Project, admin_user: User
):
    # Publishing with no access chosen opens the app to its organization only, so a
    # private app is refused only when its owner asks for anyone with the link.
    workspace, _ = _private_app(publisher, db_session, project, admin_user)
    refused = publisher.put(
        f"/api/app-workspaces/{workspace['id']}/publication/access", json={"mode": "link"}
    )
    assert refused.status_code == 409, refused.text
    assert "Library" in refused.json()["detail"] and "private" in refused.json()["detail"]
    app_id = uuid.UUID(workspace["id"])
    assert (
        db_session.exec(
            select(PublicAppPublication).where(PublicAppPublication.app_workspace_id == app_id)
        ).first()
        is None
    )
    assert (
        db_session.exec(
            select(PublicAppBundle).where(PublicAppBundle.app_workspace_id == app_id)
        ).first()
        is None
    )
    assert (
        db_session.exec(
            select(PublicAppAccessPolicy).where(PublicAppAccessPolicy.app_workspace_id == app_id)
        ).first()
        is None
    )
    assert publisher.get(f"/api/app-workspaces/{workspace['id']}").json() == workspace


def test_private_signed_in_app_cannot_commit_a_public_policy_before_publish(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
):
    workspace, personal_id = _private_app(publisher, db_session, project, admin_user)
    access_path = f"/api/app-workspaces/{workspace['id']}/publication/access"
    assert publisher.put(access_path, json={"mode": "organization"}).status_code == 200
    publication = _publish(publisher, workspace, anyone_with_the_link=False)
    link = publication["token"]
    headers = _credential(publisher, admin_user, link, host="testserver")
    assert visitor.get(f"/api/public-apps/{link}", headers=headers).status_code == 200
    refused = publisher.put(access_path, json={"mode": "link"})
    assert refused.status_code == 409, refused.text
    assert publisher.get(access_path).json()["mode"] == "organization"
    assert visitor.get(f"/api/public-apps/{link}").status_code == 401
    assert visitor.get(f"/api/public-apps/{link}", headers=headers).status_code == 200
    assert (
        publisher.get(f"/api/app-workspaces/{workspace['id']}/publication").json()["publication"]
        == publication
    )

    _move_to_library(publisher, project, workspace, personal_id)
    assert visitor.get(f"/api/public-apps/{link}").status_code == 401
    assert publisher.get(access_path).json()["mode"] == "organization"


def test_explicit_library_move_allows_publication_without_rewriting_source(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
):
    workspace, personal_id = _private_app(publisher, db_session, project, admin_user)
    access_path = f"/api/app-workspaces/{workspace['id']}/publication/access"
    assert publisher.put(access_path, json={"mode": "link"}).status_code == 409
    _move_to_library(publisher, project, workspace, personal_id)
    assert publisher.get(f"/api/app-workspaces/{workspace['id']}").json() == workspace
    assert publisher.put(access_path, json={"mode": "link"}).status_code == 200
    publication = _publish(publisher, workspace, anyone_with_the_link=False)
    manifest = visitor.get(f"/api/public-apps/{publication['token']}")
    assert manifest.status_code == 200, manifest.text
    bundle = visitor.get(manifest.json()["bundle"]["url"])
    assert bundle.status_code == 200
