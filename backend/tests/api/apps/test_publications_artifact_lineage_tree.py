"""Publication API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.apps.publications_helpers import *  # noqa: F403


class TestArtifactLineageTree:
    def test_publish_from_seeded_conversation_auto_links_parent(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        workspace = _seed_workspace(db_session, project)
        origin_res = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(workspace.id),
                "visibility": "org",
                "label": "Origin",
            },
        )
        assert origin_res.status_code == 201
        parent_id = origin_res.json()["id"]

        seed_res = admin_client.post(
            f"/api/research/conversations/from-artifact/{parent_id}",
            json={"mode": "build"},
        )
        assert seed_res.status_code == 201
        conv_id = seed_res.json()["id"]

        v2_res = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(workspace.id),
                "visibility": "org",
                "label": "v2 derived",
                "from_conversation_id": conv_id,
            },
        )
        assert v2_res.status_code == 201, v2_res.text
        assert v2_res.json()["parent_publication_id"] == parent_id

    def test_lineage_returns_parent_children_siblings(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        workspace = _seed_workspace(db_session, project)

        def _publish(label: str, from_conv: str | None = None) -> str:
            body = {
                "source_type": "document_workspace",
                "source_id": str(workspace.id),
                "visibility": "org",
                "label": label,
            }
            if from_conv is not None:
                body["from_conversation_id"] = from_conv
            res = admin_client.post(f"/api/projects/{project.id}/publications", json=body)
            assert res.status_code == 201, res.text
            return res.json()["id"]

        def _open(artifact_id: str) -> str:
            res = admin_client.post(
                f"/api/research/conversations/from-artifact/{artifact_id}",
                json={"mode": "build"},
            )
            assert res.status_code == 201
            return res.json()["id"]

        # Build: root -> v2a, v2b (siblings); v2a -> v3 (child of v2a,
        # grandchild of root).
        root_id = _publish("root")
        conv_a = _open(root_id)
        conv_b = _open(root_id)
        v2a_id = _publish("v2a", from_conv=conv_a)
        v2b_id = _publish("v2b", from_conv=conv_b)
        conv_a2 = _open(v2a_id)
        v3_id = _publish("v3", from_conv=conv_a2)

        lineage_v2a = admin_client.get(f"/api/publications/{v2a_id}/lineage")
        assert lineage_v2a.status_code == 200
        body = lineage_v2a.json()
        assert body["current"]["id"] == v2a_id
        ancestor_ids = [a["id"] for a in body["ancestors"]]
        assert ancestor_ids == [root_id]
        child_ids = [c["id"] for c in body["children"]]
        assert child_ids == [v3_id]
        sibling_ids = [s["id"] for s in body["siblings"]]
        assert sibling_ids == [v2b_id]

        # Root has two direct descendants but no ancestors or siblings.
        root_lineage = admin_client.get(f"/api/publications/{root_id}/lineage")
        assert root_lineage.status_code == 200
        root_body = root_lineage.json()
        assert root_body["ancestors"] == []
        assert root_body["siblings"] == []
        assert {c["id"] for c in root_body["children"]} == {v2a_id, v2b_id}

    def test_list_includes_descendant_count(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        workspace = _seed_workspace(db_session, project)
        root_res = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(workspace.id),
                "visibility": "org",
                "label": "root",
            },
        )
        assert root_res.status_code == 201
        root_id = root_res.json()["id"]

        seed_res = admin_client.post(
            f"/api/research/conversations/from-artifact/{root_id}",
            json={"mode": "build"},
        )
        conv_id = seed_res.json()["id"]
        child_res = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "document_workspace",
                "source_id": str(workspace.id),
                "visibility": "org",
                "label": "child",
                "from_conversation_id": conv_id,
            },
        )
        assert child_res.status_code == 201

        listing = admin_client.get(
            f"/api/projects/{project.id}/publications?source_type=document_workspace"
        )
        assert listing.status_code == 200
        by_id = {row["id"]: row for row in listing.json()}
        assert by_id[root_id]["descendant_count"] == 1
        assert by_id[child_res.json()["id"]]["descendant_count"] == 0
        assert by_id[child_res.json()["id"]]["parent_publication_id"] == root_id
