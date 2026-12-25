"""Engine integration tests over a seeded mini-project (real Postgres)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage.service.edges import record_edge
from backend.modules.search.agent_search import (
    GraphAssetSearchOptions,
    record_exploration,
    search_graph_assets,
    summarize_run_exploration,
)
from backend.modules.search.agent_search.corpus import _body_and_locators_for_row

pytestmark = pytest.mark.unit


@pytest.fixture()
def corpus(db_session: Session, project: Project) -> dict:
    """Two documents, two entities (one related, one co-mentioned), edges."""
    complaint = Document(
        project_id=project.id,
        title="Complaint against Ridgeline emissions",
        source_path="complaint.txt",
        tenant_id=project.tenant_id,
    )
    unrelated = Document(
        project_id=project.id,
        title="Quarterly catering invoice",
        source_path="invoice.txt",
        tenant_id=project.tenant_id,
    )
    db_session.add(complaint)
    db_session.add(unrelated)
    db_session.flush()
    db_session.add(
        DocumentChunk(
            document_id=complaint.id,
            chunk_index=0,
            content="Ridgeline installed a defeat device in diesel vehicles.",
            token_count=10,
            tenant_id=project.tenant_id,
        )
    )
    vw = Entity(
        project_id=project.id,
        entity_type="organization",
        canonical_name="Ridgeline AG",
        aliases=["RL"],
        tenant_id=project.tenant_id,
    )
    bosch = Entity(
        project_id=project.id,
        entity_type="organization",
        canonical_name="Robert Bosch GmbH",
        aliases=[],
        tenant_id=project.tenant_id,
    )
    db_session.add(vw)
    db_session.add(bosch)
    db_session.flush()
    db_session.add(
        EntityRelationship(
            project_id=project.id,
            from_entity_id=vw.id,
            to_entity_id=bosch.id,
            relationship_type="supplier",
            tenant_id=project.tenant_id,
        )
    )
    db_session.add(
        EntityDocumentContribution(
            project_id=project.id,
            document_id=complaint.id,
            entity_id=vw.id,
            mention_count=3,
            tenant_id=project.tenant_id,
        )
    )
    record_edge(
        db_session,
        upstream_kind=AssetKind.DOCUMENT,
        upstream_id=complaint.id,
        downstream_kind=AssetKind.ENTITY,
        downstream_id=vw.id,
        edge_type="derived_from",
        tenant_id=project.tenant_id,
    )
    db_session.flush()
    return {"complaint": complaint, "unrelated": unrelated, "vw": vw, "bosch": bosch}


def _search(db_session, project, user, query, **option_kwargs):
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(user.id))):
        return search_graph_assets(
            db_session,
            project_id=project.id,
            query=query,
            user_id=user.id,
            is_admin=True,
            options=GraphAssetSearchOptions(
                include_vector=False, include_opensearch=False, **option_kwargs
            ),
        )


class TestEngine:
    def test_name_and_lexical_hit(
        self, db_session: Session, project: Project, admin_user: User, corpus: dict
    ) -> None:
        outcome = _search(db_session, project, admin_user, "Ridgeline emissions complaint")
        keys = {(h.kind, h.asset_id) for h in outcome.frontier}
        assert ("document", corpus["complaint"].id) in keys
        assert ("entity", corpus["vw"].id) in keys
        assert ("document", corpus["unrelated"].id) not in keys
        top = outcome.hits[0]
        assert "name_match" in top.signals or "lexical" in top.signals
        result = top.as_agent_result()
        assert result["source_refs"][0]["kind"] == top.kind

    def test_graph_expansion_introduces_related_entity(
        self, db_session: Session, project: Project, admin_user: User, corpus: dict
    ) -> None:
        outcome = _search(db_session, project, admin_user, "Ridgeline emissions complaint")
        by_key = {(h.kind, h.asset_id): h for h in outcome.frontier}
        bosch_hit = by_key.get(("entity", corpus["bosch"].id))
        assert bosch_hit is not None, "entity-graph neighbor should be introduced"
        assert bosch_hit.introduced_by == "graph_expansion"

    def test_kind_filter(
        self, db_session: Session, project: Project, admin_user: User, corpus: dict
    ) -> None:
        outcome = _search(
            db_session,
            project,
            admin_user,
            "Ridgeline emissions complaint",
            kind_filter=("document",),
        )
        assert outcome.frontier
        assert all(h.kind == "document" for h in outcome.frontier)

    def test_other_project_assets_never_returned(
        self, db_session: Session, project: Project, admin_user: User, corpus: dict
    ) -> None:
        other = Project(
            name="Other",
            tenant_id=project.tenant_id,
            owner_id=admin_user.id,
        )
        db_session.add(other)
        db_session.flush()
        foreign = Document(
            project_id=other.id,
            title="Ridgeline foreign-project doc",
            source_path="foreign.txt",
            tenant_id=project.tenant_id,
        )
        db_session.add(foreign)
        db_session.flush()
        outcome = _search(db_session, project, admin_user, "Ridgeline")
        assert ("document", foreign.id) not in {(h.kind, h.asset_id) for h in outcome.frontier}

    def test_empty_query_returns_nothing(
        self, db_session: Session, project: Project, admin_user: User, corpus: dict
    ) -> None:
        outcome = _search(db_session, project, admin_user, "the of and")
        assert outcome.frontier == ()


class TestTableSampling:
    def test_datatable_search_hydration_uses_schema_without_reading_rows(self) -> None:
        row = SimpleNamespace(columns=[{"name": "symbol"}, {"name": "price"}])

        body, locator_hints = _body_and_locators_for_row(
            None,  # type: ignore[arg-type]
            AssetKind.DATATABLE.value,
            row,
            table_sample_rows=20,
        )

        assert body == "symbol price"
        assert locator_hints == {"columns": ["symbol", "price"]}


class TestExplorationRecords:
    def test_record_and_rollup(
        self, db_session: Session, project: Project, admin_user: User, corpus: dict
    ) -> None:
        conversation_id = uuid.uuid4()
        outcome = _search(db_session, project, admin_user, "Ridgeline emissions complaint")
        record = record_exploration(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            conversation_id=conversation_id,
            user_id=admin_user.id,
            query="Ridgeline emissions complaint",
            tool_name="search_project_assets",
            options={"top_k": 10},
            outcome=outcome,
        )
        db_session.flush()
        assert record.frontier_size == len(outcome.frontier) <= 50
        assert record.source_counts.get("name_match", 0) > 0

        consulted = [{"kind": "document", "id": str(corpus["complaint"].id), "locator": None}]
        cited = consulted[:1]
        coverage = summarize_run_exploration(
            db_session,
            conversation_id=conversation_id,
            consulted_refs=consulted,
            cited_refs=cited,
        )
        assert coverage is not None
        assert coverage["searches"] == 1
        assert coverage["frontier"] == len({(item["kind"], item["id"]) for item in record.frontier})
        assert coverage["read"] == 1
        assert coverage["cited"] == 1
        assert coverage["top_skipped_score"] is not None

    def test_rollup_none_without_searches(self, db_session: Session) -> None:
        assert summarize_run_exploration(db_session, conversation_id=uuid.uuid4()) is None
