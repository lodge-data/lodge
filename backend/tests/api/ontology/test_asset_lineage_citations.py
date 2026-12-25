"""Tests for asset lineage citations."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.registry.core import create_entity
from backend.models.access.users import User
from backend.models.file_asset import FileAsset
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge
from backend.modules.ontology.identity_resolution import (
    activate_entity_graph_revision,
    ensure_baseline_entity_graph_revision,
)
from backend.modules.ontology.projection.contract import start_projection_run
from backend.tests.api.apps.asset_lineage_helpers import (
    seed_document,
    seed_historical_edge,
    seed_project,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class TestCitationsEndpoint:
    """Lineage redesign: GET /api/assets/{kind}/{id}/citations
    lists every citation edge that touches the asset (incoming
    upstream->this and outgoing this->downstream). Non-citation
    edge types are filtered out — use /lineage for those."""

    def test_empty_when_no_citations(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = seed_document(db_session, project, "no-cites.txt")
        res = admin_client.get(f"/api/assets/document/{doc.id}/citations")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["citations"] == []
        assert body["asset_id"] == str(doc.id)

    def test_incoming_citation_listed(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        entity_doc = seed_document(db_session, project, "entity-doc.txt")
        source_doc = seed_document(db_session, project, "source-doc.txt")
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=source_doc.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=entity_doc.id,
            edge_type="quotes_from",
            locator={"paragraph_id": 17},
            edge_metadata={"target_locator": {"paragraph_id": 3}},
        )
        db_session.commit()

        res = admin_client.get(f"/api/assets/document/{entity_doc.id}/citations")
        body = res.json()
        assert len(body["citations"]) == 1
        c = body["citations"][0]
        assert c["direction"] == "incoming"
        assert c["other_id"] == str(source_doc.id)
        assert c["edge_type"] == "quotes_from"
        assert c["locator"] == {"paragraph_id": 17}
        assert c["target_locator"] == {"paragraph_id": 3}
        # Each row carries the cited/citing asset's display
        # name so the hover preview doesn't need a follow-up fetch.
        assert c["other_name"] == "source-doc.txt"

    def test_accessible_file_citation_includes_safe_operational_metadata(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        entity_doc = seed_document(db_session, project, "entity-media.txt")
        image = FileAsset(
            project_id=project.id,
            tenant_id=project.tenant_id,
            name="Gate image",
            filename="gate.png",
            content_type="image/png",
            size_bytes=12,
            blob_key=f"files/{project.id}/gate.bin",
            content_hash="abc123",
            extra_metadata={
                "source": "project_file_upload",
                "private_internal_note": "never expose this field",
                "operational_media": {
                    "caption": "Gate opened",
                    "source_class": "observed",
                },
            },
        )
        db_session.add(image)
        db_session.flush()
        record_edge(
            db_session,
            upstream_kind=AssetKind.FILE,
            upstream_id=image.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=entity_doc.id,
            edge_type="evidence_for",
        )
        db_session.commit()

        res = admin_client.get(f"/api/assets/document/{entity_doc.id}/citations")

        assert res.status_code == 200, res.text
        metadata = res.json()["citations"][0]["other_metadata"]
        assert metadata == {
            "content_type": "image/png",
            "content_hash": "abc123",
            "operational_media": {
                "caption": "Gate opened",
                "source_class": "observed",
            },
        }

    def test_citation_direction_and_limit_are_server_bounded(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        target = seed_document(db_session, project, "target.txt")
        source_one = seed_document(db_session, project, "source-one.txt")
        source_two = seed_document(db_session, project, "source-two.txt")
        outgoing = seed_document(db_session, project, "outgoing.txt")
        for source in (source_one, source_two):
            record_edge(
                db_session,
                upstream_kind=AssetKind.DOCUMENT,
                upstream_id=source.id,
                downstream_kind=AssetKind.DOCUMENT,
                downstream_id=target.id,
                edge_type="quotes_from",
            )
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=target.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=outgoing.id,
            edge_type="quotes_from",
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{target.id}/citations",
            params={"direction": "incoming", "limit": 1},
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert len(body["citations"]) == 1
        assert body["citations"][0]["direction"] == "incoming"
        assert body["has_more"] is True

    def test_citation_of_a_hard_deleted_asset_is_withheld(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        """Row security withholds an edge unless both its ends are readable,
        and nobody can read a deleted end. The endpoint must answer without
        the stale citation rather than fail on it.
        """
        entity_doc = seed_document(db_session, project, "still-here.txt")
        ghost_doc = seed_document(db_session, project, "soon-deleted.txt")
        ghost_id = ghost_doc.id
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=ghost_doc.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=entity_doc.id,
            edge_type="cites",
        )
        # Hard-delete the source after the edge exists.
        db_session.delete(ghost_doc)
        db_session.commit()

        res = admin_client.get(f"/api/assets/document/{entity_doc.id}/citations")
        assert res.status_code == 200, res.text
        assert res.json()["citations"] == []
        assert str(ghost_id) not in res.text

    def test_other_name_lookup_is_batched_not_n_plus_1(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        """The name lookup groups ids by kind so each kind is
        one SELECT regardless of how many citations point to that
        kind. This test seeds N source documents citing the same
        target and asserts every row gets the right name — a
        single-row implementation accidentally aliased to the last
        seeded name would fail this.
        """
        entity_doc = seed_document(db_session, project, "target.txt")
        sources = [seed_document(db_session, project, f"source-{i}.txt") for i in range(5)]
        for source in sources:
            record_edge(
                db_session,
                upstream_kind=AssetKind.DOCUMENT,
                upstream_id=source.id,
                downstream_kind=AssetKind.DOCUMENT,
                downstream_id=entity_doc.id,
                edge_type="cites",
            )
        db_session.commit()

        res = admin_client.get(f"/api/assets/document/{entity_doc.id}/citations")
        body = res.json()
        assert len(body["citations"]) == 5
        names = {c["other_name"] for c in body["citations"]}
        assert names == {f"source-{i}.txt" for i in range(5)}

    def test_outgoing_citation_listed(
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
            edge_type="cites",
        )
        db_session.commit()

        res = admin_client.get(f"/api/assets/document/{source.id}/citations")
        body = res.json()
        assert len(body["citations"]) == 1
        c = body["citations"][0]
        assert c["direction"] == "outgoing"
        assert c["other_id"] == str(target.id)
        assert c["edge_type"] == "cites"

    def test_entity_citations_include_active_merged_members(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        source = seed_document(db_session, project, "member-source.txt")
        envelope = start_projection_run(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.DOCUMENT,
            source_asset_id=source.id,
            trigger_kind="api_test",
            projector_id="api_entity_projector",
            write_scope=f"api:{source.id}",
            stage_statuses={"entity_projection": {"status": "running"}},
        )[1]
        canonical = create_entity(
            db_session,
            project.id,
            "person",
            "Canonical Person",
            {},
            projection_envelope=envelope,
        )
        member = create_entity(
            db_session,
            project.id,
            "person",
            "Member Person",
            {},
            projection_envelope=envelope,
        )
        baseline = ensure_baseline_entity_graph_revision(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
        revision = EntityGraphRevision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_number=baseline.revision_number + 1,
            status=GRAPH_REVISION_INACTIVE,
            parent_revision_id=baseline.id,
            source_kind="resolution_run",
        )
        db_session.add(revision)
        db_session.flush()
        db_session.add(
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical.id,
                member_entity_id=member.id,
                membership_status="merged",
            )
        )
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=source.id,
            downstream_kind=AssetKind.ENTITY,
            downstream_id=member.id,
            edge_type="cites",
        )
        db_session.commit()
        activate_entity_graph_revision(
            db_session,
            revision_id=revision.id,
            tenant_id=project.tenant_id,
        )
        db_session.commit()

        response = admin_client.get(f"/api/assets/entity/{canonical.id}/citations")

        assert response.status_code == 200
        citations = response.json()["citations"]
        assert len(citations) == 1
        assert citations[0]["direction"] == "incoming"
        assert citations[0]["other_id"] == str(source.id)

    def test_non_citation_edges_filtered_out(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        a = seed_document(db_session, project, "a.txt")
        b = seed_document(db_session, project, "b.txt")
        # System edge — must NOT appear in /citations output.
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=a.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=b.id,
            edge_type="derived_from",
        )
        # Citation edge — MUST appear.
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=a.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=b.id,
            edge_type="cites",
        )
        db_session.commit()

        res = admin_client.get(f"/api/assets/document/{b.id}/citations")
        body = res.json()
        assert len(body["citations"]) == 1
        assert body["citations"][0]["edge_type"] == "cites"

    def test_cross_project_neighbor_is_withheld_from_non_owner(
        self,
        user_client: TestClient,
        admin_user: User,
        normal_user: User,
        db_session: Session,
    ) -> None:
        """Security fix: a citation pointing at an asset in a
        project the caller can't reach must not leak cross-project
        sibling metadata via the citations endpoint. Row security
        withholds the whole edge, not only the neighbor's name.
        """
        mine = seed_project(db_session, normal_user, "cite-mine")
        theirs = seed_project(db_session, admin_user, "cite-theirs")
        origin = seed_document(db_session, mine, "cite_origin.txt")
        neighbor = seed_document(db_session, theirs, "sensitive-name.txt")
        seed_historical_edge(
            db_session,
            tenant_id=mine.tenant_id,
            upstream_kind=AssetKind.DOCUMENT.value,
            upstream_id=neighbor.id,
            downstream_kind=AssetKind.DOCUMENT.value,
            downstream_id=origin.id,
            edge_type="quotes_from",
            emitter_kind="system",
        )
        db_session.commit()

        res = user_client.get(f"/api/assets/document/{origin.id}/citations")
        assert res.status_code == 200
        assert res.json()["citations"] == []
        assert str(neighbor.id) not in res.text
        assert "sensitive-name" not in res.text

    def test_cross_project_neighbor_visible_to_owner_of_both(
        self,
        user_client: TestClient,
        normal_user: User,
        db_session: Session,
    ) -> None:
        """When the caller owns BOTH projects, the cross-project
        citation's ``other_name`` is NOT redacted and ``accessible``
        stays true. Pairs with the redaction test above."""
        a_proj = seed_project(db_session, normal_user, "cite-a-owned")
        b_proj = seed_project(db_session, normal_user, "cite-b-owned")
        origin = seed_document(db_session, a_proj, "both-cite-origin.txt")
        source = seed_document(db_session, b_proj, "both-cite-source.txt")
        seed_historical_edge(
            db_session,
            tenant_id=a_proj.tenant_id,
            upstream_kind=AssetKind.DOCUMENT.value,
            upstream_id=source.id,
            downstream_kind=AssetKind.DOCUMENT.value,
            downstream_id=origin.id,
            edge_type="quotes_from",
            emitter_kind="system",
        )
        db_session.commit()

        res = user_client.get(f"/api/assets/document/{origin.id}/citations")
        body = res.json()
        c = body["citations"][0]
        assert c["accessible"] is True
        assert c["other_name"] == "both-cite-source.txt"

    def test_cross_tenant_citation_not_returned(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        """The edge SELECT must tenant-scope its reads. Forge an
        edge with a foreign tenant_id and assert it doesn't surface
        on the origin's citations even when the admin caller can
        otherwise see everything. Defense in depth against a
        misconfigured writer producing a cross-tenant edge.
        """
        from backend.models.assets.edges import AssetEdge

        origin = seed_document(db_session, project, "tenant-origin.txt")
        ghost = seed_document(db_session, project, "tenant-ghost.txt")
        # Bypass record_edge's tenant-defaulting and stamp a foreign
        # tenant directly. This is what a misconfigured writer or a
        # future bug would produce; the read path must filter it out.
        foreign_edge = AssetEdge(
            upstream_kind=AssetKind.DOCUMENT.value,
            upstream_id=ghost.id,
            downstream_kind=AssetKind.DOCUMENT.value,
            downstream_id=origin.id,
            edge_type="cites",
            tenant_id=uuid.uuid4(),  # foreign tenant
            emitter_kind="system",
        )
        db_session.add(foreign_edge)
        db_session.commit()

        res = admin_client.get(f"/api/assets/document/{origin.id}/citations")
        body = res.json()
        # Edge with foreign tenant_id must NOT appear in the response.
        assert body["citations"] == []
