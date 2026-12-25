"""Publication API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.apps.publications_helpers import *  # noqa: F403


class TestArtifactLineageSources:
    def test_from_artifact_creates_conversation_with_seed(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        workspace = _seed_workspace(db_session, project)
        create_res = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(workspace.id),
                "visibility": "org",
                "label": "Origin v1",
            },
        )
        assert create_res.status_code == 201
        artifact_id = create_res.json()["id"]

        open_res = admin_client.post(
            f"/api/research/conversations/from-artifact/{artifact_id}",
            json={"mode": "build"},
        )
        assert open_res.status_code == 201, open_res.text
        conv = open_res.json()
        assert conv["seeded_from_artifact_id"] == artifact_id
        assert conv["seeded_workspace_kind"] == "publication"
        assert conv["seeded_workspace_id"] == artifact_id
        assert conv["title"].startswith("From:")

    def test_from_artifact_unknown_is_404(self, admin_client: TestClient):
        response = admin_client.post(
            f"/api/research/conversations/from-artifact/{uuid.uuid4()}",
            json={"mode": "research"},
        )
        assert response.status_code == 404

    def test_from_workspace_accepts_document_workspace_live(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        workspace = _seed_workspace(db_session, project)
        response = admin_client.post(
            "/api/research/conversations/from-workspace",
            json={
                "workspace_kind": "document_workspace",
                "workspace_id": str(workspace.id),
                "mode": "build",
            },
        )
        assert response.status_code == 201, response.text
        conv = response.json()
        assert conv["seeded_workspace_kind"] == "document_workspace"
        assert conv["seeded_workspace_id"] == str(workspace.id)
        # Live workspaces don't stamp artifact lineage — only published ones do.
        assert conv["seeded_from_artifact_id"] is None

    def test_from_workspace_accepts_transform_live(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        transform = _seed_transform(db_session, project, admin_user)
        response = admin_client.post(
            "/api/research/conversations/from-workspace",
            json={
                "workspace_kind": "transform",
                "workspace_id": str(transform.id),
                "mode": "build",
            },
        )
        assert response.status_code == 201, response.text
        conv = response.json()
        assert conv["seeded_workspace_kind"] == "transform"
        assert conv["seeded_workspace_id"] == str(transform.id)
        assert conv["seeded_from_artifact_id"] is None

    def test_from_workspace_publication_stamps_artifact_id(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        workspace = _seed_workspace(db_session, project)
        pub = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(workspace.id),
                "visibility": "org",
                "label": "Pub via from-workspace",
            },
        ).json()

        response = admin_client.post(
            "/api/research/conversations/from-workspace",
            json={
                "workspace_kind": "publication",
                "workspace_id": pub["id"],
                "mode": "research",
            },
        )
        assert response.status_code == 201, response.text
        conv = response.json()
        assert conv["seeded_workspace_kind"] == "publication"
        assert conv["seeded_workspace_id"] == pub["id"]
        assert conv["seeded_from_artifact_id"] == pub["id"]

    def test_from_workspace_seed_resolves_entity_source_network(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        """An entity-source NetworkWorkspace must return a materializable
        seed pair so the frontend can open it as the first workspace tab.
        """
        from backend.models.workspaces.network import NetworkWorkspace

        ws = NetworkWorkspace(
            project_id=project.id,
            name="Ontology network",
            source_type="entities",
        )
        db_session.add(ws)
        db_session.commit()
        db_session.refresh(ws)

        create_res = admin_client.post(
            "/api/research/conversations/from-workspace",
            json={
                "workspace_kind": "network",
                "workspace_id": str(ws.id),
                "mode": "build",
            },
        )
        assert create_res.status_code == 201, create_res.text
        conv_id = create_res.json()["id"]

        seed_res = admin_client.get(f"/api/research/conversations/{conv_id}/seed")
        assert seed_res.status_code == 200, seed_res.text
        body = seed_res.json()
        _assert_seed_pair(body, kind="network", workspace_id=ws.id)

        tab_res = admin_client.post(
            f"/api/research/conversations/{conv_id}/tabs",
            json={
                "workspace_kind": body["seed"]["workspace_kind"],
                "workspace_id": body["seed"]["workspace_id"],
            },
        )
        assert tab_res.status_code == 201, tab_res.text
        tab_state = tab_res.json()
        assert tab_state["active_tab_id"] == tab_state["tabs"][0]["id"]
        assert tab_state["tabs"][0]["workspace_kind"] == "network"
        assert tab_state["tabs"][0]["workspace_id"] == str(ws.id)

    def test_from_workspace_seed_resolves_mapping_source_network(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        """Mapping-source NetworkWorkspace seed opens as a network tab."""
        from backend.models.workspaces.network import NetworkWorkspace

        mapping, _node_dt, _edge_dt = _seed_network_mapping(db_session, project)
        ws = NetworkWorkspace(
            project_id=project.id,
            name="Team network",
            source_type="mapping",
            mapping_id=mapping.id,
        )
        db_session.add(ws)
        db_session.commit()
        db_session.refresh(ws)

        create_res = admin_client.post(
            "/api/research/conversations/from-workspace",
            json={
                "workspace_kind": "network",
                "workspace_id": str(ws.id),
                "mode": "build",
            },
        )
        assert create_res.status_code == 201, create_res.text
        conv_id = create_res.json()["id"]

        seed_res = admin_client.get(f"/api/research/conversations/{conv_id}/seed")
        assert seed_res.status_code == 200, seed_res.text
        body = seed_res.json()
        _assert_seed_pair(body, kind="network", workspace_id=ws.id)

        tab_res = admin_client.post(
            f"/api/research/conversations/{conv_id}/tabs",
            json={
                "workspace_kind": body["seed"]["workspace_kind"],
                "workspace_id": body["seed"]["workspace_id"],
            },
        )
        assert tab_res.status_code == 201, tab_res.text
        tab_state = tab_res.json()
        assert tab_state["tabs"][0]["workspace_kind"] == "network"
        assert tab_state["tabs"][0]["workspace_id"] == str(ws.id)
