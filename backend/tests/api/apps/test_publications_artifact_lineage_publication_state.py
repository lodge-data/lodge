"""Publication API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.apps.publications_helpers import *  # noqa: F403


class TestArtifactLineagePublicationState:
    def test_workspace_state_rejects_cross_user_conversation(
        self,
        client: TestClient,
        db_session: Session,
        admin_user: User,
        normal_user: User,
    ):
        """A user must not be able to open tabs on another user's
        conversation. Same blast radius as the old publication-pointer
        IDOR, now enforced on the tab materialization
        endpoint.
        """
        from backend.models.projects.projects import Project as ProjectModel

        shared_project = ProjectModel(
            id=uuid.uuid4(),
            name="Shared",
            owner_id=admin_user.id,
        )
        db_session.add(shared_project)
        db_session.commit()

        admin_headers = _auth_headers(admin_user)
        user_headers = _auth_headers(normal_user)

        victim_conv = client.post(
            "/api/research/conversations",
            json={"project_id": str(shared_project.id), "title": "victim"},
            headers=admin_headers,
        ).json()["id"]

        hijack = client.post(
            f"/api/research/conversations/{victim_conv}/tabs",
            json={
                "workspace_kind": "network",
                "workspace_id": str(uuid.uuid4()),
            },
            headers=user_headers,
        )
        assert hijack.status_code == 404, hijack.text

    def test_document_workspace_publication_seed_materializes_publication_tab(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        """Document publication seeds must materialize the publication tab,
        not the underlying live workspace.
        """
        workspace = _seed_workspace(db_session, project)
        pub = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(workspace.id),
                "visibility": "org",
                "label": "Document pub pointer test",
            },
        ).json()

        conv_id = admin_client.post(
            "/api/research/conversations/from-workspace",
            json={
                "workspace_kind": "publication",
                "workspace_id": pub["id"],
                "mode": "research",
            },
        ).json()["id"]

        seed_res = admin_client.get(f"/api/research/conversations/{conv_id}/seed")
        assert seed_res.status_code == 200, seed_res.text
        body = seed_res.json()
        _assert_seed_pair(body, kind="publication", workspace_id=pub["id"])

        tab_res = admin_client.post(
            f"/api/research/conversations/{conv_id}/tabs",
            json={
                "workspace_kind": body["seed"]["workspace_kind"],
                "workspace_id": body["seed"]["workspace_id"],
            },
        )
        assert tab_res.status_code == 201, tab_res.text
        tab_state = tab_res.json()
        assert tab_state["tabs"][0]["workspace_kind"] == "publication"
        assert tab_state["tabs"][0]["workspace_id"] == pub["id"]

    def test_entity_publication_seed_renders_snapshot_not_live_ontology(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ):
        """Opening an entity-graph publication must seed the chat with
        the publication id, not the live network workspace id.
        """
        from backend.models.workspaces.network import NetworkWorkspace

        ws = NetworkWorkspace(
            project_id=project.id,
            name="Project network",
            source_type="entities",
        )
        db_session.add(ws)
        db_session.commit()
        db_session.refresh(ws)

        # Direct DB insert: the entity-graph publish path needs an
        # entity graph to snapshot, and seeding one with mappings is
        # heavier than this test needs. We're verifying the seed-
        # endpoint routing, not the publish pipeline.
        entity_pub = PublishedDataset(
            project_id=project.id,
            source_type="network",
            source_id=ws.id,
            source_name_at_publish=ws.name,
            published_by=admin_user.id,
            visibility="org",
            label="Frozen entity snapshot",
            description=None,
            schema_version=1,
            payload={
                "schema_version": 1,
                "source_kind": "entities",
                "settings": {},
                "nodes": [],
                "edges": [],
                "stats": {
                    "total_entities": 0,
                    "total_relationships": 0,
                    "returned_nodes": 0,
                    "returned_edges": 0,
                    "communities_detected": 0,
                    "type_counts": {},
                    "relationship_type_counts": {},
                },
            },
        )
        db_session.add(entity_pub)
        db_session.commit()
        db_session.refresh(entity_pub)

        conv_id = admin_client.post(
            "/api/research/conversations/from-workspace",
            json={
                "workspace_kind": "publication",
                "workspace_id": str(entity_pub.id),
                "mode": "research",
            },
        ).json()["id"]

        seed_res = admin_client.get(f"/api/research/conversations/{conv_id}/seed")
        assert seed_res.status_code == 200, seed_res.text
        body = seed_res.json()
        _assert_seed_pair(body, kind="publication", workspace_id=entity_pub.id)

        tab_res = admin_client.post(
            f"/api/research/conversations/{conv_id}/tabs",
            json={
                "workspace_kind": body["seed"]["workspace_kind"],
                "workspace_id": body["seed"]["workspace_id"],
            },
        )
        assert tab_res.status_code == 201, tab_res.text
        tab_state = tab_res.json()
        assert tab_state["tabs"][0]["workspace_kind"] == "publication"
        assert tab_state["tabs"][0]["workspace_id"] == str(entity_pub.id)

    def test_publication_seed_remains_publication_after_tab_open(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        """A chat seeded from a publication must keep its publication
        identity after the frontend materializes the first tab.
        """
        from backend.models.workspaces.network import NetworkWorkspace

        mapping, _node_dt, _edge_dt = _seed_network_mapping(db_session, project)
        ws = NetworkWorkspace(
            project_id=project.id,
            name="Network for pub pointer",
            source_type="mapping",
            mapping_id=mapping.id,
        )
        db_session.add(ws)
        db_session.commit()
        db_session.refresh(ws)

        pub = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "network",
                "source_id": str(ws.id),
                "visibility": "org",
                "label": "Pub for pointer test",
            },
        ).json()

        conv_id = admin_client.post(
            "/api/research/conversations/from-workspace",
            json={
                "workspace_kind": "publication",
                "workspace_id": pub["id"],
                "mode": "research",
            },
        ).json()["id"]

        seed_res = admin_client.get(f"/api/research/conversations/{conv_id}/seed")
        assert seed_res.status_code == 200, seed_res.text
        body = seed_res.json()
        _assert_seed_pair(body, kind="publication", workspace_id=pub["id"])

        tab_res = admin_client.post(
            f"/api/research/conversations/{conv_id}/tabs",
            json={
                "workspace_kind": body["seed"]["workspace_kind"],
                "workspace_id": body["seed"]["workspace_id"],
            },
        )
        assert tab_res.status_code == 201, tab_res.text

        reopened_seed_res = admin_client.get(f"/api/research/conversations/{conv_id}/seed")
        assert reopened_seed_res.status_code == 200, reopened_seed_res.text
        reopened = reopened_seed_res.json()
        assert reopened["seed"] is None
        assert reopened["active_tab_id"] == reopened["tabs"][0]["id"]
        assert reopened["tabs"][0]["workspace_kind"] == "publication"
        assert reopened["tabs"][0]["workspace_id"] == pub["id"]

    def test_workspace_state_pointer_rejects_unauthorized_publication(
        self,
        client: TestClient,
        db_session: Session,
        admin_user: User,
        normal_user: User,
    ):
        """A user cannot open an unreachable publication as their own
        conversation tab.
        """
        from backend.models.projects.projects import Project as ProjectModel

        admin_project = ProjectModel(
            id=uuid.uuid4(),
            name="Admin-only",
            owner_id=admin_user.id,
        )
        user_project = ProjectModel(
            id=uuid.uuid4(),
            name="Normal user's",
            owner_id=normal_user.id,
        )
        db_session.add(admin_project)
        db_session.add(user_project)
        db_session.commit()
        admin_ws = _seed_workspace(db_session, admin_project)

        user_headers = _auth_headers(normal_user)
        pub = PublishedDataset(
            project_id=admin_project.id,
            source_type="document_workspace",
            source_id=admin_ws.id,
            source_name_at_publish=admin_ws.name,
            published_by=admin_user.id,
            visibility="personal",
            label="Admin-only pub",
            description=None,
            schema_version=1,
            payload={"schema_version": 1, "content": "Private"},
        )
        db_session.add(pub)
        db_session.commit()
        db_session.refresh(pub)

        conv_id = client.post(
            "/api/research/conversations",
            json={"project_id": str(user_project.id), "title": "attacker"},
            headers=user_headers,
        ).json()["id"]

        save_res = client.post(
            f"/api/research/conversations/{conv_id}/tabs",
            json={
                "workspace_kind": "publication",
                "workspace_id": str(pub.id),
            },
            headers=user_headers,
        )
        assert save_res.status_code == 404, save_res.text

        seed_res = client.get(
            f"/api/research/conversations/{conv_id}/seed",
            headers=user_headers,
        )
        assert seed_res.status_code == 200
        body = seed_res.json()
        assert body == {"tabs": [], "active_tab_id": None, "seed": None}
