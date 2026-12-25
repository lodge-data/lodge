"""Publication API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.apps.publications_helpers import *  # noqa: F403


class TestNetworkPublications:
    def test_publish_network_mapping_and_retrieve_snapshot(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        mapping, _, _ = _seed_network_mapping(db_session, project)

        created = admin_client.post(
            f"/api/projects/{project.id}/publications",
            json={
                "source_type": "network",
                "source_id": str(mapping.id),
                "visibility": "org",
                "label": "Publishable net v1",
            },
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["source_type"] == "network"
        assert body["source_name_at_publish"] == "Publishable network"

        listing = admin_client.get(f"/api/projects/{project.id}/publications?source_type=network")
        assert listing.status_code == 200
        rows = listing.json()
        labels = {r["label"] for r in rows}
        assert "Publishable net v1" in labels
        # ``source_kind`` discriminates mapping snapshots from
        # entity-graph snapshots so the dataset switcher can route
        # each to the correct viewer without fetching the full payload.
        kinds = {r["label"]: r["source_kind"] for r in rows}
        assert kinds["Publishable net v1"] == "mapping"

        detail = admin_client.get(f"/api/publications/{body['id']}")
        assert detail.status_code == 200
        detail_body = detail.json()
        assert detail_body["source_kind"] == "mapping"
        payload = detail_body["payload"]
        assert payload["mapping"]["display_name"] == "Publishable network"
        assert payload["mapping"]["node_id_col"] == "person_id"
        assert len(payload["nodes"]) == 3
        assert len(payload["edges"]) == 2
        assert payload["facets"]["dept"]["type"] == "multi"

    def test_listing_distinguishes_mapping_and_entity_publications(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        """The dataset switcher dispatches publications to the
        correct viewer using the ``source_kind`` discriminator. The
        listing endpoint must therefore expose it for every row,
        and entity-graph publications (which ship without a
        ``mapping`` block) must report ``source_kind == "entities"``
        so the frontend doesn't try to render them through the
        mapping viewer.
        """
        entity_pub = PublishedDataset(
            project_id=project.id,
            source_type="network",
            source_id=uuid.uuid4(),
            source_name_at_publish="Ontology snapshot",
            published_by=admin_user.id,
            visibility="org",
            label="Frozen ontology",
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

        listing = admin_client.get(f"/api/projects/{project.id}/publications?source_type=network")
        assert listing.status_code == 200
        kinds = {r["label"]: r["source_kind"] for r in listing.json()}
        assert kinds["Frozen ontology"] == "entities"

        detail = admin_client.get(f"/api/publications/{entity_pub.id}")
        assert detail.status_code == 200
        body = detail.json()
        assert body["source_kind"] == "entities"
        # Defining trait of entity-graph snapshots: no ``mapping`` block.
        assert "mapping" not in body["payload"]
