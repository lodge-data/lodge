"""Single-pass extraction cites its evidence to chunk and page, and honours the
source contract's allowed entity and relationship types."""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.extraction.single_pass import (
    persist_document_extraction,
    resolve_single_pass_document,
)
from backend.core.ontology.extraction.single_pass_citations import EvidenceLocator
from backend.core.ontology.extraction.single_pass_shared import assemble_document_text
from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.ontology_resolution_observations import OntologyRawObservation
from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets.entity_resolver_chunks import (
    document_chunks_for_resolver,
)
from backend.modules.document_citations.page_text import load_document_pages
from backend.modules.ontology import create_relationship_type, create_type_definition
from backend.modules.ontology.foundry.records import (
    DocumentExtraction,
    EntityRecord,
    RecordMention,
    RecordRelation,
)
from backend.tests.support.document_citation_fixtures import (
    PAGE_1,
    PagedDocument,
    make_paged_document,
)

ACME_CONTEXT = "Acme Corp is headquartered in Springfield."
JANE_CONTEXT = "Jane Roe works at Acme Corp as general counsel."
# Whitespace and a straight quote where the page has a line-break hyphen and
# curly quotes: still the same words.
BEACON_CONTEXT = 'Beacon LLC hired  Jane Roe in 2019 after a recognised "conflict review".'


def _seed_ontology(session: Session, project: Project) -> None:
    for name, description in (
        ("organization", "A company, agency, or other organization."),
        ("person", "An individual human being."),
    ):
        create_type_definition(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name.title(),
            description=description,
        )
    create_relationship_type(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="employed_by",
        display_name="Employed By",
        from_entity_type="person",
        to_entity_type="organization",
        cardinality="many_to_one",
        description="A person is employed by an organization.",
    )
    session.commit()


def _extraction(document_id: uuid.UUID) -> DocumentExtraction:
    return DocumentExtraction(
        document_id=str(document_id),
        records=[
            EntityRecord(
                record_id="o1",
                canonical_name="Acme Corp",
                entity_type="organization",
                mentions=[RecordMention(surface="Acme Corp", context=ACME_CONTEXT)],
            ),
            EntityRecord(
                record_id="p1",
                canonical_name="Jane Roe",
                entity_type="person",
                mentions=[RecordMention(surface="Jane Roe", context=JANE_CONTEXT)],
            ),
            EntityRecord(
                record_id="o2",
                canonical_name="Beacon LLC",
                entity_type="organization",
                mentions=[RecordMention(surface="Beacon LLC", context=BEACON_CONTEXT)],
            ),
        ],
        relations=[
            RecordRelation(
                subject_record_id="p1",
                predicate="employed_by",
                object_record_id="o1",
                polarity="asserted",
                evidence_context=JANE_CONTEXT,
            )
        ],
        extractor={"kind": "test", "model": "fake", "prompt_version": "er-v1"},
    )


def _locator(session: Session, paged: PagedDocument) -> EvidenceLocator:
    chunks = document_chunks_for_resolver(session, paged.id, paged.document.title)

    def _page_texts(pages: tuple[int, ...]) -> dict[int, str]:
        loaded = load_document_pages(session, document_id=paged.id, page_numbers=pages)
        return {number: page.text for number, page in loaded.items()}

    return EvidenceLocator(assemble_document_text(chunks), _page_texts)


def _persist(session: Session, project: Project, paged: PagedDocument, **kwargs: Any) -> dict:
    result = persist_document_extraction(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        document_id=paged.id,
        extraction=_extraction(paged.id),
        embedding=None,
        evidence_locator=_locator(session, paged),
        **kwargs,
    )
    session.commit()
    return result


def _contribution_locators(session: Session, project: Project) -> dict[str, dict | None]:
    rows = session.exec(
        select(OntologyEntityContribution).where(
            col(OntologyEntityContribution.project_id) == project.id
        )
    ).all()
    return {row.entity_name: row.evidence_locator for row in rows}


def _expected(paged: PagedDocument, chunk_index: int, page: int, window: str) -> dict:
    chunk = paged.chunks[chunk_index]
    start = chunk.content.index(window.split()[0])
    return {
        "chunk_id": str(chunk.id),
        "chunk_index": chunk_index,
        "page_number": page,
        "start_offset": start,
    }


def test_contributions_and_lineage_edges_cite_chunk_and_page(
    db_session: Session, project: Project
) -> None:
    _seed_ontology(db_session, project)
    paged = make_paged_document(db_session, project)

    result = _persist(db_session, project, paged)

    assert result["created"] == 3
    locators = _contribution_locators(db_session, project)
    acme = locators["Acme Corp"]
    assert acme == {
        **_expected(paged, 0, 1, ACME_CONTEXT),
        "end_offset": len(ACME_CONTEXT),
    }
    assert PAGE_1[acme["start_offset"] : acme["end_offset"]] == ACME_CONTEXT

    jane = locators["Jane Roe"]
    assert jane is not None
    # Chunk 1 spans pages 2 and 3; the window is on page 2's element text.
    assert {k: jane[k] for k in ("chunk_index", "page_number")} == {
        "chunk_index": 1,
        "page_number": 2,
    }
    chunk_1 = paged.chunks[1].content
    assert chunk_1[jane["start_offset"] : jane["end_offset"]] == JANE_CONTEXT

    beacon = locators["Beacon LLC"]
    assert beacon is not None
    assert beacon["page_number"] == 3
    located = chunk_1[beacon["start_offset"] : beacon["end_offset"]]
    assert located.startswith("Beacon LLC hired Jane Roe") and located.endswith("review”.")

    edges = db_session.exec(
        select(AssetEdge).where(
            col(AssetEdge.upstream_id) == paged.id,
            col(AssetEdge.edge_type) == "produces",
        )
    ).all()
    entity_names = {
        entity.id: entity.canonical_name
        for entity in db_session.exec(
            select(Entity).where(col(Entity.project_id) == project.id)
        ).all()
    }
    assert {entity_names[edge.downstream_id]: edge.locator for edge in edges} == locators


def test_relationship_contribution_cites_its_evidence(
    db_session: Session, project: Project
) -> None:
    _seed_ontology(db_session, project)
    paged = make_paged_document(db_session, project)

    _persist(db_session, project, paged)

    contribution = db_session.exec(
        select(OntologyRelationshipContribution).where(
            col(OntologyRelationshipContribution.project_id) == project.id
        )
    ).one()
    locator = contribution.evidence_locator
    assert locator is not None
    assert locator["page_number"] == 2
    assert paged.chunks[1].content[locator["start_offset"] : locator["end_offset"]] == JANE_CONTEXT


def test_uncitable_evidence_writes_no_locator(db_session: Session, project: Project) -> None:
    _seed_ontology(db_session, project)
    paged = make_paged_document(db_session, project)
    extraction = DocumentExtraction(
        document_id=str(paged.id),
        records=[
            EntityRecord(
                record_id="o9",
                canonical_name="Initech",
                entity_type="organization",
                mentions=[RecordMention(surface="Initech", context="Initech was never named.")],
            )
        ],
        extractor={"kind": "test", "model": "fake"},
    )

    persist_document_extraction(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        document_id=paged.id,
        extraction=extraction,
        embedding=None,
        evidence_locator=_locator(db_session, paged),
    )
    db_session.commit()

    assert _contribution_locators(db_session, project) == {"Initech": None}
    edge = db_session.exec(select(AssetEdge).where(col(AssetEdge.upstream_id) == paged.id)).one()
    assert edge.locator is None


def _observations(session: Session, project: Project, kind: str) -> list[OntologyRawObservation]:
    return list(
        session.exec(
            select(OntologyRawObservation).where(
                col(OntologyRawObservation.project_id) == project.id,
                col(OntologyRawObservation.observation_kind) == kind,
            )
        ).all()
    )


def test_entities_outside_allowed_types_are_parked_not_written(
    db_session: Session, project: Project
) -> None:
    _seed_ontology(db_session, project)
    paged = make_paged_document(db_session, project)

    result = _persist(db_session, project, paged, allowed_entity_types=("Person",))

    assert result["created"] == 1
    assert result["entities_out_of_scope"] == 2
    assert result["funnel"]["entities_out_of_scope"] == 2
    names = {
        e.canonical_name
        for e in db_session.exec(select(Entity).where(col(Entity.project_id) == project.id))
    }
    assert names == {"Jane Roe"}
    parked = _observations(db_session, project, "entity_type_out_of_scope")
    assert {row.raw_value["canonical_name"] for row in parked} == {"Acme Corp", "Beacon LLC"}
    assert {row.raw_name for row in parked} == {"organization"}
    acme = next(row for row in parked if row.raw_value["canonical_name"] == "Acme Corp")
    assert acme.raw_value["allowed_entity_types"] == ["person"]
    assert acme.raw_value["evidence_locator"]["page_number"] == 1
    # Jane's employer never bound, so the relation is parked, not dropped.
    assert len(_observations(db_session, project, "relation_endpoint_unbound")) == 1

    # Re-extraction replaces the parked rows instead of duplicating them.
    _persist(db_session, project, paged, allowed_entity_types=("person",))
    assert len(_observations(db_session, project, "entity_type_out_of_scope")) == 2


def test_relationships_outside_allowed_types_are_parked_not_written(
    db_session: Session, project: Project
) -> None:
    _seed_ontology(db_session, project)
    paged = make_paged_document(db_session, project)

    result = _persist(db_session, project, paged, allowed_relationship_types=("manages",))

    assert result["created"] == 3
    assert result["relationships"] == 0
    assert result["relations_out_of_scope"] == 1
    assert (
        db_session.exec(
            select(EntityRelationship).where(col(EntityRelationship.project_id) == project.id)
        ).all()
        == []
    )
    parked = _observations(db_session, project, "relation_relationship_type_out_of_scope")
    assert len(parked) == 1
    assert parked[0].raw_value["resolved_relationship_type"] == "employed_by"
    assert parked[0].raw_value["evidence_locator"]["page_number"] == 2


@pytest.mark.parametrize(
    "scope",
    [
        {},
        {"allowed_entity_types": ("*",), "allowed_relationship_types": ("*",)},
        {
            "allowed_entity_types": ("person", "organization"),
            "allowed_relationship_types": ("employed_by",),
        },
    ],
)
def test_in_scope_or_unrestricted_extraction_writes_everything(
    db_session: Session, project: Project, scope: dict
) -> None:
    _seed_ontology(db_session, project)
    paged = make_paged_document(db_session, project)

    result = _persist(db_session, project, paged, **scope)

    assert result["created"] == 3
    assert result["relationships"] == 1
    assert result["entities_out_of_scope"] == 0
    assert result["relations_out_of_scope"] == 0


def test_live_resolver_threads_chunk_pages_and_contract_scope(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    session_factory,
    project: Project,
) -> None:
    _seed_ontology(db_session, project)
    paged = make_paged_document(db_session, project)
    extraction = _extraction(paged.id)
    seen: dict[str, str] = {}

    def _fake_extract(client, count_tokens, *, text, **kwargs):
        seen["text"] = text
        return extraction

    monkeypatch.setattr(
        "backend.modules.ontology.foundry.chunked_extractor.extract_document_chunked",
        _fake_extract,
    )
    monkeypatch.setattr("backend.core.llm.client.make_sync_chat_client", lambda agent: object())
    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_agent",
        lambda session: SimpleNamespace(base_url="http://llm.local", model="m", provider="p"),
    )
    monkeypatch.setattr(
        "backend.modules.asset_graph.assets.document_entity_resolver.validate_llm_base_url",
        lambda url, error_cls=RuntimeError: None,
    )
    monkeypatch.setattr(
        "backend.modules.ontology.vocabulary_resolution.project_type_embedding_context",
        lambda session, *, tenant_id, project_id: None,
    )

    result = asyncio.run(
        resolve_single_pass_document(
            project_id=project.id,
            chunks=document_chunks_for_resolver(db_session, paged.id, paged.document.title),
            session_factory=session_factory,
            allowed_entity_types=("person",),
        )
    )

    assert seen["text"] == "\n\n".join(chunk.content for chunk in paged.chunks)
    assert result["created"] == 1
    assert result["entities_out_of_scope"] == 2
    db_session.expire_all()
    assert _contribution_locators(db_session, project)["Jane Roe"]["page_number"] == 2
