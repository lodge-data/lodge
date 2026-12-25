"""Publication API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.modules.permissions import add_member
from backend.tests.api.apps.publications_helpers import *  # noqa: F403
from backend.tests.support.asset_sharing_api import restrict


class TestPublicationsApi:
    def test_admin_can_publish_org_wide(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        workspace = _seed_workspace(db_session, project)

        response = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(workspace.id),
                "visibility": "org",
                "label": "Approved Round 1",
                "description": "Initial codebook",
            },
        )

        assert response.status_code == 201, response.text
        body = response.json()
        assert body["visibility"] == "org"
        assert body["label"] == "Approved Round 1"
        assert body["source_name_at_publish"] == "Workspace for publishing"

    def test_editor_cannot_publish_org_wide(
        self,
        client: TestClient,
        db_session: Session,
        admin_user: User,
        normal_user: User,
    ):
        project = Project(
            id=uuid.uuid4(),
            name="Shared",
            owner_id=admin_user.id,
        )
        db_session.add(project)
        db_session.commit()
        project = _scope_project_to_user(db_session, project, normal_user)
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="editor",
        )
        db_session.commit()
        workspace = _seed_workspace(db_session, project)

        response = client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(workspace.id),
                "visibility": "org",
                "label": "Cannot publish org",
            },
            headers=_auth_headers(normal_user),
        )
        assert response.status_code == 404, response.text

    def test_user_can_publish_personal(
        self,
        client: TestClient,
        db_session: Session,
        normal_user: User,
    ):
        project = Project(
            id=uuid.uuid4(),
            name="My Project",
            owner_id=normal_user.id,
        )
        db_session.add(project)
        db_session.commit()
        project = _scope_project_to_user(db_session, project, normal_user)
        workspace = _seed_workspace(db_session, project)

        response = client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(workspace.id),
                "visibility": "personal",
                "label": "My draft",
            },
            headers=_auth_headers(normal_user),
        )
        assert response.status_code == 201, response.text
        assert response.json()["visibility"] == "personal"

    def test_list_respects_visibility_rules(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        workspace = _seed_workspace(db_session, project)

        org_res = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(workspace.id),
                "visibility": "org",
                "label": "Org pub",
            },
        )
        assert org_res.status_code == 201

        personal_res = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(workspace.id),
                "visibility": "personal",
                "label": "Admin's personal",
            },
        )
        assert personal_res.status_code == 201

        listing = admin_client.get(
            f"/api/projects/{project.id}/publications?source_type=document_workspace"
        )
        assert listing.status_code == 200, listing.text
        labels = {r["label"] for r in listing.json()}
        assert labels == {"Org pub", "Admin's personal"}

    def test_publisher_can_unpublish_their_own(
        self,
        client: TestClient,
        db_session: Session,
        normal_user: User,
    ):
        project = Project(id=uuid.uuid4(), name="P", owner_id=normal_user.id)
        db_session.add(project)
        db_session.commit()
        project = _scope_project_to_user(db_session, project, normal_user)
        workspace = _seed_workspace(db_session, project)
        headers = _auth_headers(normal_user)

        created = client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(workspace.id),
                "visibility": "personal",
                "label": "Mine",
            },
            headers=headers,
        )
        publication_id = created.json()["id"]

        delete_res = client.delete(f"/api/publications/{publication_id}", headers=headers)
        assert delete_res.status_code == 204, delete_res.text

    def test_admin_can_unpublish_others(
        self,
        client: TestClient,
        db_session: Session,
        admin_user: User,
        normal_user: User,
    ):
        project = Project(id=uuid.uuid4(), name="P", owner_id=normal_user.id)
        db_session.add(project)
        db_session.commit()
        project = _scope_project_to_user(db_session, project, normal_user)
        workspace = _seed_workspace(db_session, project)

        created = client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(workspace.id),
                "visibility": "personal",
                "label": "User's",
            },
            headers=_auth_headers(normal_user),
        )
        publication_id = created.json()["id"]

        delete_res = client.delete(
            f"/api/publications/{publication_id}",
            headers=_auth_headers(admin_user),
        )
        assert delete_res.status_code == 204, delete_res.text

    def test_unknown_source_type_is_400(
        self,
        admin_client: TestClient,
        project: Project,
    ):
        response = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "not_a_thing",
                "source_id": str(uuid.uuid4()),
                "visibility": "org",
                "label": "Nope",
            },
        )
        # Pydantic Literal on source_type makes this 422 before reaching the
        # handler; either 400 or 422 is acceptable from the caller's view.
        assert response.status_code in (400, 422), response.text

    def test_missing_source_workspace_is_404(
        self,
        admin_client: TestClient,
        project: Project,
    ):
        response = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(uuid.uuid4()),
                "visibility": "org",
                "label": "Ghost",
            },
        )
        assert response.status_code == 404, response.text

    def test_cross_project_source_is_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user: User,
        project: Project,
    ):
        # A workspace belongs to `other_project`, but the POST is directed
        # at `project`. The handler must not serialize the other project's
        # content into a publication owned by this project.
        other_project = Project(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            name="Other",
            owner_id=admin_user.id,
        )
        db_session.add(other_project)
        db_session.commit()
        other_workspace = _seed_workspace(db_session, other_project)

        response = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(other_workspace.id),
                "visibility": "org",
                "label": "Smuggled",
            },
        )
        assert response.status_code == 404, response.text

    def test_editor_cannot_publish_a_source_outside_their_audience(
        self,
        client: TestClient,
        db_session: Session,
        admin_user: User,
        normal_user: User,
    ):
        project = Project(id=uuid.uuid4(), name="Restricted source", owner_id=admin_user.id)
        db_session.add(project)
        db_session.commit()
        project = _scope_project_to_user(db_session, project, normal_user)
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="editor",
        )
        db_session.commit()
        workspace = _seed_workspace(db_session, project)

        workspace_id = workspace.id
        client.headers.update(_auth_headers(admin_user))
        restrict(client, db_session, project, "document_workspace", workspace_id)

        response = client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(workspace_id),
                "visibility": "personal",
                "label": "Forbidden snapshot",
            },
            headers=_auth_headers(normal_user),
        )
        assert response.status_code == 404, response.text

    def test_get_single_publication_includes_payload(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        workspace = _seed_workspace(db_session, project)
        created = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(workspace.id),
                "visibility": "org",
                "label": "Detail test",
            },
        )
        publication_id = created.json()["id"]

        detail = admin_client.get(f"/api/publications/{publication_id}")
        assert detail.status_code == 200, detail.text
        body = detail.json()
        assert "payload" in body
        assert body["payload"]["name"] == "Workspace for publishing"
        assert body["payload"]["materialized_text"] == "Published operational evidence."
