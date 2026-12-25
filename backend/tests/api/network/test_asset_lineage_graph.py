"""Tests for asset lineage graph."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    EntityResolutionDecision,
)
from backend.models.projects.projects import Project
from backend.models.transforms import Transform
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge
from backend.modules.ontology.identity_resolution import (
    activate_entity_graph_revision,
    create_entity_graph_revision,
)
from backend.tests.api.apps.asset_lineage_helpers import seed_document

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class TestLineageEndpointBasics:
    def test_entity_lineage_combines_active_resolution_component_sources(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        canonical = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="person",
            canonical_name="Canonical person",
        )
        member = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="person",
            canonical_name="Merged person",
        )
        db_session.add_all([canonical, member])
        db_session.flush()
        sources = [
            seed_document(db_session, project, "canonical-source.txt"),
            seed_document(db_session, project, "member-source.txt"),
        ]
        for source, entity in zip(sources, [canonical, member], strict=True):
            record_edge(
                db_session,
                upstream_kind=AssetKind.DOCUMENT,
                upstream_id=source.id,
                downstream_kind=AssetKind.ENTITY,
                downstream_id=entity.id,
                edge_type="produces",
            )
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=sources[0].id,
            downstream_kind=AssetKind.ENTITY,
            downstream_id=member.id,
            edge_type="produces",
        )
        decision = EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
            pair_key=":".join(sorted((str(canonical.id), str(member.id)))),
            source_entity_id=canonical.id,
            candidate_entity_id=member.id,
            source_entity_snapshot={"id": str(canonical.id)},
            candidate_entity_snapshot={"id": str(member.id)},
            source_kind="test",
            evidence_label="same_entity",
            evidence_value="1",
            status=RESOLUTION_DECISION_ACCEPTED,
            protected=True,
            winner_entity_id=canonical.id,
            retired_entity_id=member.id,
            resolved_outcome="same_entity",
        )
        db_session.add(decision)
        db_session.flush()
        revision = create_entity_graph_revision(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_kind="test",
            source_decision_ids=[decision.id],
        )
        activate_entity_graph_revision(
            db_session,
            revision_id=revision.id,
            tenant_id=project.tenant_id,
        )
        db_session.commit()

        response = admin_client.get(
            f"/api/assets/entity/{canonical.id}/lineage",
            params={"direction": "upstream", "depth": 1},
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert {node["id"] for node in body["nodes"]} == {
            str(canonical.id),
            *(str(source.id) for source in sources),
        }
        assert {edge["upstream_id"] for edge in body["edges"]} == {
            str(source.id) for source in sources
        }
        assert {edge["downstream_id"] for edge in body["edges"]} == {
            str(canonical.id)
        }
        assert {
            edge["upstream_id"]: edge["edge_count"] for edge in body["edges"]
        }[str(sources[0].id)] == 2

    def test_origin_only_when_no_edges(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = seed_document(db_session, project, "isolated.txt")
        res = admin_client.get(f"/api/assets/document/{doc.id}/lineage")
        assert res.status_code == 200
        body = res.json()
        assert body["origin"]["id"] == str(doc.id)
        assert len(body["nodes"]) == 1
        assert body["edges"] == []

    def test_walks_upstream_chain(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        """doc_c ← doc_b ← doc_a (asking about c should return all three)."""
        a = seed_document(db_session, project, "a.txt")
        b = seed_document(db_session, project, "b.txt")
        c = seed_document(db_session, project, "c.txt")
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=a.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=b.id,
            edge_type="derived_from",
        )
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=b.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=c.id,
            edge_type="derived_from",
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{c.id}/lineage",
            params={"direction": "upstream", "depth": 5},
        )
        assert res.status_code == 200
        body = res.json()
        ids = {n["id"] for n in body["nodes"]}
        assert ids == {str(a.id), str(b.id), str(c.id)}
        assert len(body["edges"]) == 2

    def test_lineage_enforces_node_and_edge_caps(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        origin = seed_document(db_session, project, "origin.txt")
        children = [seed_document(db_session, project, f"child-{index}.txt") for index in range(3)]
        for child in children:
            record_edge(
                db_session,
                upstream_kind=AssetKind.DOCUMENT,
                upstream_id=origin.id,
                downstream_kind=AssetKind.DOCUMENT,
                downstream_id=child.id,
                edge_type="derived_from",
            )
        db_session.commit()

        node_capped = admin_client.get(
            f"/api/assets/document/{origin.id}/lineage",
            params={
                "direction": "downstream",
                "depth": 1,
                "max_nodes": 2,
                "max_edges": 10,
            },
        )

        assert node_capped.status_code == 200, node_capped.text
        body = node_capped.json()
        assert len(body["nodes"]) == 2
        assert len(body["edges"]) == 1
        assert body["limits"]["node_limit_reached"] is True

        edge_capped = admin_client.get(
            f"/api/assets/document/{origin.id}/lineage",
            params={
                "direction": "downstream",
                "depth": 1,
                "max_nodes": 10,
                "max_edges": 1,
            },
        )

        assert edge_capped.status_code == 200, edge_capped.text
        body = edge_capped.json()
        assert len(body["edges"]) == 1
        assert body["limits"]["edge_limit_reached"] is True

    def test_non_entity_neighbors_are_prioritized_before_entity_fanout(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        origin = seed_document(db_session, project, "origin-with-fanout.txt")
        transform = Transform(
            project_id=project.id,
            tenant_id=project.tenant_id,
            display_name="Important transform",
            kind="sql",
            source_code="select 1",
            inputs=[],
        )
        db_session.add(transform)
        db_session.flush()

        for index in range(3):
            entity = Entity(
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_type="condition",
                canonical_name=f"Entity {index}",
            )
            db_session.add(entity)
            db_session.flush()
            record_edge(
                db_session,
                upstream_kind=AssetKind.DOCUMENT,
                upstream_id=origin.id,
                downstream_kind=AssetKind.ENTITY,
                downstream_id=entity.id,
                edge_type="derived_from",
            )
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=origin.id,
            downstream_kind=AssetKind.TRANSFORM,
            downstream_id=transform.id,
            edge_type="derived_from",
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{origin.id}/lineage",
            params={
                "direction": "downstream",
                "depth": 1,
                "max_nodes": 2,
                "max_edges": 4,
            },
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert {
            (edge["downstream_kind"], edge["downstream_id"]) for edge in body["edges"]
        } == {(AssetKind.TRANSFORM.value, str(transform.id))}
        assert {node["kind"] for node in body["nodes"]} == {
            AssetKind.DOCUMENT.value,
            AssetKind.TRANSFORM.value,
        }
        assert body["limits"]["node_limit_reached"] is True

    def test_lineage_edges_are_asset_level_with_provenance_summary(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        source = seed_document(db_session, project, "source.txt")
        target = seed_document(db_session, project, "target.txt")
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=source.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=target.id,
            edge_type="quotes_from",
            locator={"paragraph_id": 4},
            downstream_locator={"paragraph_id": 9},
        )
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=source.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=target.id,
            edge_type="quotes_from",
            locator={"paragraph_id": 5},
            downstream_locator={"paragraph_id": 10},
        )
        db_session.commit()

        res = admin_client.get(f"/api/assets/document/{target.id}/lineage")

        assert res.status_code == 200
        edge = res.json()["edges"][0]
        assert edge["edge_count"] == 2
        assert edge["has_locator_provenance"] is True
        assert edge["granular_edge_sample_id"]
        assert "locator" not in edge
        assert "target_locator" not in edge

    def test_depth_limit_cuts_chain(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        a = seed_document(db_session, project, "a2.txt")
        b = seed_document(db_session, project, "b2.txt")
        c = seed_document(db_session, project, "c2.txt")
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=a.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=b.id,
            edge_type="derived_from",
        )
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=b.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=c.id,
            edge_type="derived_from",
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{c.id}/lineage",
            params={"direction": "upstream", "depth": 1},
        )
        body = res.json()
        ids = {n["id"] for n in body["nodes"]}
        # depth=1 from c only reaches b, not a.
        assert ids == {str(b.id), str(c.id)}

    def test_both_direction_walks_upstream_and_downstream(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        a = seed_document(db_session, project, "a3.txt")
        b = seed_document(db_session, project, "b3.txt")
        c = seed_document(db_session, project, "c3.txt")
        # a → b → c; query from b in both directions reaches both.
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=a.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=b.id,
            edge_type="derived_from",
        )
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=b.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=c.id,
            edge_type="derived_from",
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{b.id}/lineage",
            params={"direction": "both", "depth": 1},
        )
        ids = {n["id"] for n in res.json()["nodes"]}
        assert ids == {str(a.id), str(b.id), str(c.id)}

    def test_depth_zero_returns_origin_only(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        a = seed_document(db_session, project, "a4.txt")
        b = seed_document(db_session, project, "b4.txt")
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=a.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=b.id,
            edge_type="derived_from",
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{b.id}/lineage",
            params={"depth": 0},
        )
        body = res.json()
        assert len(body["nodes"]) == 1
        assert body["edges"] == []

    def test_depth_over_max_is_422(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        a = seed_document(db_session, project, "a5.txt")
        res = admin_client.get(
            f"/api/assets/document/{a.id}/lineage",
            params={"depth": 99},
        )
        assert res.status_code == 422

    def test_unknown_kind_is_422(self, admin_client: TestClient) -> None:
        res = admin_client.get(f"/api/assets/not-real-kind/{uuid.uuid4()}/lineage")
        assert res.status_code == 422

    def test_unknown_asset_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.get(f"/api/assets/document/{uuid.uuid4()}/lineage")
        assert res.status_code == 404

    def test_non_owner_is_404(
        self,
        user_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = seed_document(db_session, project, "owned.txt")
        res = user_client.get(f"/api/assets/document/{doc.id}/lineage")
        assert res.status_code == 404
