"""Single-pass extractor: bind extracted entity records to defined types + persist."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.core.ontology.extraction.single_pass import (
    persist_extracted_entities,
    persist_extracted_relationships,
)
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology import create_type_definition
from backend.modules.ontology.foundry.records import DocumentExtraction, EntityRecord
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.ontology.vocabulary_resolution.type_embeddings import TypeEmbeddingContext


def _make_document(db_session: Session, project: Project) -> uuid.UUID:
    """A real Document row: contribution/provenance rows FK to documents.id."""
    from backend.models.documents.documents import Document

    doc = Document(
        title="sp-test",
        source_path=f"/sp/{uuid.uuid4()}",
        mime_type="text/plain",
        project_id=project.id,
        tenant_id=project.tenant_id,
        processing_status="complete",
        chunk_count=0,
    )
    db_session.add(doc)
    db_session.flush()
    return doc.id


def _fake_encoder(texts: list[str]) -> list[list[float]]:
    out: list[list[float]] = []
    for text in texts:
        low = text.lower()
        if low == "firm":
            out.append([0.95, 0.31, 0.0])  # ~0.95 cosine with organization
        elif "(organization)" in low:
            out.append([1.0, 0.0, 0.0])
        elif "(person)" in low:
            out.append([0.0, 1.0, 0.0])
        else:
            out.append([0.0, 0.0, 0.0])
    return out


def _seed_types(db_session: Session, project: Project) -> None:
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="organization",
        display_name="Organization",
        description="A company, agency, or other organization.",
    )
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="person",
        display_name="Person",
        description="An individual human being.",
    )
    db_session.commit()


def test_persist_extracted_entities_binds_and_skips_unresolved(
    db_session: Session, project: Project
) -> None:
    _seed_types(db_session, project)
    document_id = _make_document(db_session, project)
    extraction = DocumentExtraction(
        document_id=str(document_id),
        records=[
            EntityRecord(record_id="r1", canonical_name="Acme Corp", entity_type="organization"),
            EntityRecord(record_id="r2", canonical_name="Beacon LLC", entity_type="firm"),
            EntityRecord(record_id="r3", canonical_name="Halley", entity_type="comet"),
        ],
        extractor={"kind": "test", "model": "fake", "prompt_version": "er-v1"},
    )
    _run, envelope = start_projection_run(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document_id,
        trigger_kind="single_pass_extraction",
        projector_id=f"single-pass:{document_id}",
        write_scope=f"single-pass:{document_id}",
    )

    result = persist_extracted_entities(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        document_id=document_id,
        extraction=extraction,
        projection_envelope=envelope,
        embedding=TypeEmbeddingContext(embed_texts=_fake_encoder),
    )
    db_session.commit()

    # r1 binds by exact type name; r2 ("firm") binds by embedding; r3 ("comet")
    # resolves to nothing and is left as a governance observation.
    assert result.entities_created == 2
    assert result.entities_unresolved == 1
    assert set(result.bound_by_record_id) == {"r1", "r2"}
    assert result.bound_by_record_id["r1"].entity_type == "organization"
    assert result.bound_by_record_id["r2"].entity_type == "organization"

    rows = db_session.exec(select(Entity).where(col(Entity.project_id) == project.id)).all()
    assert {r.canonical_name for r in rows} == {"Acme Corp", "Beacon LLC"}
    assert all(r.entity_type == "organization" for r in rows)


def test_persist_extracted_entities_bounds_overlong_llm_name(
    db_session: Session, project: Project
) -> None:
    """An overlong LLM-emitted name truncates to the canonical_name column limit
    (512) instead of raising StringDataRightTruncation at commit; the full name is
    preserved in the unbounded aliases array."""
    _seed_types(db_session, project)
    document_id = _make_document(db_session, project)
    long_name = "A" * 600
    extraction = DocumentExtraction(
        document_id=str(document_id),
        records=[
            EntityRecord(record_id="r1", canonical_name=long_name, entity_type="organization"),
        ],
        extractor={"kind": "test"},
    )
    _run, envelope = start_projection_run(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document_id,
        trigger_kind="single_pass_extraction",
        projector_id=f"single-pass:{document_id}",
        write_scope=f"single-pass:{document_id}",
    )

    result = persist_extracted_entities(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        document_id=document_id,
        extraction=extraction,
        projection_envelope=envelope,
        embedding=None,
    )
    db_session.commit()

    assert result.entities_created == 1
    entity = result.bound_by_record_id["r1"].entity
    assert len(entity.canonical_name) == 512
    assert entity.canonical_name == long_name[:512]
    # The full untrusted name survives in the unbounded aliases array (never-drop).
    assert long_name in entity.aliases


def test_persist_extracted_entities_string_only_without_encoder(
    db_session: Session, project: Project
) -> None:
    _seed_types(db_session, project)
    document_id = _make_document(db_session, project)
    extraction = DocumentExtraction(
        document_id=str(document_id),
        records=[
            EntityRecord(record_id="r1", canonical_name="Jane Roe", entity_type="person"),
            EntityRecord(record_id="r2", canonical_name="Beacon LLC", entity_type="firm"),
        ],
        extractor={"kind": "test"},
    )
    _run, envelope = start_projection_run(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document_id,
        trigger_kind="single_pass_extraction",
        projector_id=f"single-pass:{document_id}",
        write_scope=f"single-pass:{document_id}",
    )

    result = persist_extracted_entities(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        document_id=document_id,
        extraction=extraction,
        projection_envelope=envelope,
        embedding=None,
    )
    db_session.commit()

    # No encoder -> only the exact-name "person" binds; "firm" stays unresolved.
    assert result.entities_created == 1
    assert result.entities_unresolved == 1
    assert set(result.bound_by_record_id) == {"r1"}


def _setup_employment(db_session: Session, project: Project):
    """person + organization types, an employed_by relationship type, and two
    bound entities (a person and an org). Returns (envelope, bound_map, person, org)."""
    from backend.core.ontology.extraction.single_pass import _BoundEntity
    from backend.core.ontology.registry.core import create_entity
    from backend.modules.ontology import create_relationship_type

    _seed_types(db_session, project)
    create_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="employed_by",
        display_name="Employed By",
        from_entity_type="person",
        to_entity_type="organization",
        cardinality="many_to_one",
        description="A person is employed by an organization.",
    )
    db_session.commit()
    document_id = _make_document(db_session, project)
    _run, envelope = start_projection_run(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document_id,
        trigger_kind="single_pass_extraction",
        projector_id=f"single-pass:{document_id}",
        write_scope=f"single-pass:{document_id}",
    )
    person = create_entity(
        db_session, project.id, "person", "Jane Roe", projection_envelope=envelope
    )
    org = create_entity(
        db_session, project.id, "organization", "Acme Corp", projection_envelope=envelope
    )
    db_session.flush()
    bound = {
        "p1": _BoundEntity(entity=person, entity_type="person"),
        "o1": _BoundEntity(entity=org, entity_type="organization"),
    }
    return envelope, bound, person, org, document_id


def _relation(polarity: str):
    from backend.modules.ontology.foundry.records import RecordRelation

    return RecordRelation(
        subject_record_id="p1",
        predicate="employed_by",
        object_record_id="o1",
        polarity=polarity,
        evidence_context=f"evidence ({polarity})",
    )


def _edges(db_session, person, org):
    return db_session.exec(
        select(EntityRelationship).where(
            col(EntityRelationship.from_entity_id) == person.id,
            col(EntityRelationship.to_entity_id) == org.id,
        )
    ).all()


def _contributions(db_session, project):
    return db_session.exec(
        select(OntologyRelationshipContribution).where(
            col(OntologyRelationshipContribution.project_id) == project.id
        )
    ).all()


def test_asserted_relation_creates_edge_and_contribution(
    db_session: Session, project: Project
) -> None:

    envelope, bound, person, org, document_id = _setup_employment(db_session, project)
    extraction = DocumentExtraction(document_id="d", relations=[_relation("asserted")])
    result = persist_extracted_relationships(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        document_id=document_id,
        extraction=extraction,
        bound_by_record_id=bound,
        projection_envelope=envelope,
        embedding=None,
    )
    db_session.commit()

    assert result.edges_created == 1
    assert result.denials_recorded == 0
    edges = _edges(db_session, person, org)
    assert len(edges) == 1
    assert edges[0].relationship_type == "employed_by"
    assert edges[0].review_status == "accepted"
    contribs = _contributions(db_session, project)
    assert len(contribs) == 1
    assert contribs[0].polarity == "asserted"
    assert contribs[0].relationship_id == edges[0].id


def _persist_relations(db_session, project, envelope, bound, document_id, relations):
    result = persist_extracted_relationships(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        document_id=document_id,
        extraction=DocumentExtraction(document_id="d", relations=relations),
        bound_by_record_id=bound,
        projection_envelope=envelope,
        embedding=None,
    )
    db_session.commit()
    return result


def test_relation_between_two_records_bound_to_one_entity_is_parked_not_projected(
    db_session: Session, project: Project
) -> None:
    from backend.core.ontology.extraction.single_pass_relationships import (
        RELATION_DROP_SELF_LOOP,
    )
    from backend.modules.ontology.foundry.records import RecordRelation

    envelope, bound, person, _org, document_id = _setup_employment(db_session, project)
    bound["p2"] = bound["p1"]
    relation = RecordRelation(
        subject_record_id="p1",
        predicate="employed_by",
        object_record_id="p2",
        polarity="asserted",
        evidence_context="same person named twice",
    )

    result = _persist_relations(db_session, project, envelope, bound, document_id, [relation])

    assert result.edges_created == 0
    assert result.relations_rejected_self_loop == 1
    assert [item["reason"] for item in result.dropped_relations] == [RELATION_DROP_SELF_LOOP]
    assert (
        db_session.exec(
            select(EntityRelationship).where(col(EntityRelationship.from_entity_id) == person.id)
        ).all()
        == []
    )


def test_relation_to_an_archived_entity_is_parked_not_projected(
    db_session: Session, project: Project
) -> None:
    from datetime import UTC, datetime

    from backend.core.ontology.extraction.single_pass_relationships import (
        RELATION_DROP_ENDPOINT_UNBOUND,
    )

    envelope, bound, person, org, document_id = _setup_employment(db_session, project)
    org.archived_at = datetime.now(UTC)
    db_session.add(org)
    db_session.flush()

    result = _persist_relations(
        db_session, project, envelope, bound, document_id, [_relation("asserted")]
    )

    assert result.edges_created == 0
    assert [item["reason"] for item in result.dropped_relations] == [RELATION_DROP_ENDPOINT_UNBOUND]
    assert _edges(db_session, person, org) == []


def test_registry_rejects_self_loop_and_archived_endpoints(
    db_session: Session, project: Project
) -> None:
    from datetime import UTC, datetime

    import pytest

    from backend.core.ontology.registry.relationships import create_relationship
    from backend.modules.ontology.projection.contract import ProjectionContractError

    envelope, _bound, person, org, _document_id = _setup_employment(db_session, project)

    with pytest.raises(ProjectionContractError, match="distinct"):
        create_relationship(
            db_session,
            project.id,
            person.id,
            person.id,
            "employed_by",
            projection_envelope=envelope,
        )

    org.archived_at = datetime.now(UTC)
    db_session.add(org)
    db_session.flush()
    with pytest.raises(ProjectionContractError, match="archived"):
        create_relationship(
            db_session,
            project.id,
            person.id,
            org.id,
            "employed_by",
            projection_envelope=envelope,
        )


def test_denied_relation_records_edge_less_negative_fact(
    db_session: Session, project: Project
) -> None:

    envelope, bound, person, org, document_id = _setup_employment(db_session, project)
    extraction = DocumentExtraction(document_id="d", relations=[_relation("negated")])
    result = persist_extracted_relationships(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        document_id=document_id,
        extraction=extraction,
        bound_by_record_id=bound,
        projection_envelope=envelope,
        embedding=None,
    )
    db_session.commit()

    # A denial is NEVER an edge -- it is an edge-less negative fact.
    assert result.edges_created == 0
    assert result.denials_recorded == 1
    assert _edges(db_session, person, org) == []
    contribs = _contributions(db_session, project)
    assert len(contribs) == 1
    assert contribs[0].polarity == "negated"
    assert contribs[0].relationship_id is None


def test_conflicting_assertion_and_denial_flags_edge_for_review(
    db_session: Session, project: Project
) -> None:

    envelope, bound, person, org, document_id = _setup_employment(db_session, project)
    extraction = DocumentExtraction(
        document_id="d", relations=[_relation("asserted"), _relation("negated")]
    )
    result = persist_extracted_relationships(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        document_id=document_id,
        extraction=extraction,
        bound_by_record_id=bound,
        projection_envelope=envelope,
        embedding=None,
    )
    db_session.commit()

    assert result.edges_created == 1
    assert result.edges_flagged_review == 1
    edges = _edges(db_session, person, org)
    assert len(edges) == 1
    assert edges[0].review_status == "proposed"
    contribs = _contributions(db_session, project)
    assert {c.polarity for c in contribs} == {"asserted", "negated"}
    # Both contributions sit on the edge so the conflict is visible for review.
    assert all(c.relationship_id == edges[0].id for c in contribs)


def test_persist_document_extraction_end_to_end(db_session: Session, project: Project) -> None:
    from backend.core.ontology.extraction.single_pass import persist_document_extraction
    from backend.modules.ontology import create_relationship_type
    from backend.modules.ontology.foundry.records import RecordRelation

    _seed_types(db_session, project)
    create_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="employed_by",
        display_name="Employed By",
        from_entity_type="person",
        to_entity_type="organization",
        cardinality="many_to_one",
        description="A person is employed by an organization.",
    )
    db_session.commit()

    document_id = _make_document(db_session, project)
    extraction = DocumentExtraction(
        document_id=str(document_id),
        records=[
            EntityRecord(record_id="p1", canonical_name="Jane Roe", entity_type="person"),
            EntityRecord(record_id="o1", canonical_name="Acme Corp", entity_type="organization"),
            EntityRecord(record_id="o2", canonical_name="Globex", entity_type="organization"),
        ],
        relations=[
            RecordRelation(
                subject_record_id="p1",
                predicate="employed_by",
                object_record_id="o1",
                polarity="asserted",
                evidence_context="Jane works at Acme.",
            ),
            RecordRelation(
                subject_record_id="p1",
                predicate="employed_by",
                object_record_id="o2",
                polarity="negated",
                evidence_context="Jane does not work at Globex.",
            ),
        ],
        extractor={"kind": "test", "model": "fake"},
    )
    result = persist_document_extraction(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        document_id=document_id,
        extraction=extraction,
        embedding=None,
    )
    db_session.commit()

    assert result["created"] == 3
    # Only the asserted relation becomes an edge; the denial is an edge-less fact.
    assert result["relationships"] == 1
    assert result["denials_recorded"] == 1
    assert result["run_id"] is not None
    # The touched defined types are surfaced so the asset can dispatch resolution.
    assert result["entity_types_touched"] == ["organization", "person"]
    edges = db_session.exec(
        select(EntityRelationship).where(col(EntityRelationship.project_id) == project.id)
    ).all()
    assert len(edges) == 1


def test_persist_document_extraction_funnel_arithmetic(
    db_session: Session, project: Project
) -> None:
    """The funnel counts every stage from a canned extraction, including the
    unparsed (parked) items and the per-stage drop reasons."""
    from backend.core.ontology.extraction.single_pass import persist_document_extraction
    from backend.models.knowledge.ontology_projections import OntologyProjectionRun
    from backend.modules.ontology import create_relationship_type
    from backend.modules.ontology.foundry.records import RecordRelation

    _seed_types(db_session, project)
    create_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="employed_by",
        display_name="Employed By",
        from_entity_type="person",
        to_entity_type="organization",
        cardinality="many_to_one",
        description="A person is employed by an organization.",
    )
    db_session.commit()

    document_id = _make_document(db_session, project)
    extraction = DocumentExtraction(
        document_id=str(document_id),
        extraction_state="partial",
        notes="n" * 600,
        records=[
            EntityRecord(record_id="p1", canonical_name="Jane Roe", entity_type="person"),
            EntityRecord(record_id="o1", canonical_name="Acme Corp", entity_type="organization"),
            # "comet" resolves to no defined type -> unbound.
            EntityRecord(record_id="x1", canonical_name="Halley", entity_type="comet"),
        ],
        relations=[
            # Asserted + denied for the same triple: edge created, flagged.
            RecordRelation(
                subject_record_id="p1",
                predicate="employed_by",
                object_record_id="o1",
                polarity="asserted",
                evidence_context="Jane works at Acme.",
            ),
            RecordRelation(
                subject_record_id="p1",
                predicate="employed_by",
                object_record_id="o1",
                polarity="negated",
                evidence_context="Jane no longer works at Acme.",
            ),
            # Object record never bound -> dropped as unbound.
            RecordRelation(
                subject_record_id="p1",
                predicate="employed_by",
                object_record_id="x1",
                polarity="asserted",
                evidence_context="Jane rides Halley.",
            ),
            # Predicate resolves to no defined relationship type -> dropped.
            RecordRelation(
                subject_record_id="p1",
                predicate="frolics_with",
                object_record_id="o1",
                polarity="asserted",
                evidence_context="Jane frolics with Acme.",
            ),
        ],
        unparsed_records=[{"item": {"canonical_name": "junk"}, "reason": "bad json"}],
        unparsed_relations=[{"item": {"predicate": "??"}, "reason": "bad json"}],
        extractor={"kind": "test", "model": "fake"},
    )
    result = persist_document_extraction(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        document_id=document_id,
        extraction=extraction,
        embedding=None,
    )
    db_session.commit()

    funnel = result["funnel"]
    assert funnel["records_extracted"] == 4
    assert funnel["records_parsed"] == 3
    assert funnel["entities_bound"] == 2
    assert funnel["entities_unbound"] == 1
    assert funnel["relations_extracted"] == 5
    assert funnel["relations_parsed"] == 4
    assert funnel["relations_dropped_unbound"] == 1
    assert funnel["relations_dropped_unresolved"] == 1
    assert funnel["edges_created"] == 1
    assert funnel["denials_recorded"] == 0
    assert funnel["edges_flagged_review"] == 1
    assert funnel["extraction_state"] == "partial"
    assert funnel["notes"] == "n" * 500
    # 2 parse failures + 2 bind-failed relations, all parked.
    assert result["items_parked"] == 4

    # The standalone (no-envelope) path completes its own run, stamps the
    # funnel integers, and persists the funnel dict in metadata.
    run = db_session.get(OntologyProjectionRun, uuid.UUID(result["run_id"]))
    assert run is not None
    assert run.status == "completed"
    assert run.completed_at is not None
    assert run.metadata_json["funnel"] == funnel
    assert run.records_extracted == 4
    assert run.records_parsed == 3
    assert run.entities_bound == 2
    assert run.entities_unbound == 1
    assert run.relations_parsed == 4
    assert run.edges_created == 1
    # Output counts are stamped by the completion path.
    assert run.entity_count == 2
    assert run.relationship_count == 1


def test_persist_document_extraction_without_envelope_fails_run_on_failed_output(
    db_session: Session, project: Project
) -> None:
    """A categorically failed extraction must not leave a green (or running)
    projection run behind on the standalone path."""
    from backend.core.ontology.extraction.single_pass import persist_document_extraction
    from backend.models.knowledge.ontology_projections import OntologyProjectionRun

    _seed_types(db_session, project)
    document_id = _make_document(db_session, project)
    extraction = DocumentExtraction(
        document_id=str(document_id),
        extraction_state="failed",
        notes="provider returned no parseable output",
        extractor={"kind": "test"},
    )
    result = persist_document_extraction(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        document_id=document_id,
        extraction=extraction,
        embedding=None,
    )
    db_session.commit()

    run = db_session.get(OntologyProjectionRun, uuid.UUID(result["run_id"]))
    assert run is not None
    assert run.status == "failed"
    assert run.completed_at is not None
    assert run.failure_summary == "provider returned no parseable output"


def test_persist_document_extraction_entities_only_skips_relationships(
    db_session: Session, project: Project
) -> None:
    """An ``entities_only`` contract (project_relationships=False) still binds and
    persists entities from the single read, but projects no relationships, denials,
    or contributions."""
    from backend.core.ontology.extraction.single_pass import persist_document_extraction
    from backend.modules.ontology import create_relationship_type
    from backend.modules.ontology.foundry.records import RecordRelation

    _seed_types(db_session, project)
    create_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="employed_by",
        display_name="Employed By",
        from_entity_type="person",
        to_entity_type="organization",
        cardinality="many_to_one",
        description="A person is employed by an organization.",
    )
    db_session.commit()

    document_id = _make_document(db_session, project)
    extraction = DocumentExtraction(
        document_id=str(document_id),
        records=[
            EntityRecord(record_id="p1", canonical_name="Jane Roe", entity_type="person"),
            EntityRecord(record_id="o1", canonical_name="Acme Corp", entity_type="organization"),
        ],
        relations=[
            RecordRelation(
                subject_record_id="p1",
                predicate="employed_by",
                object_record_id="o1",
                polarity="asserted",
                evidence_context="Jane works at Acme.",
            ),
        ],
        extractor={"kind": "test", "model": "fake"},
    )
    result = persist_document_extraction(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        document_id=document_id,
        extraction=extraction,
        embedding=None,
        project_relationships=False,
    )
    db_session.commit()

    assert result["created"] == 2
    assert result["relationships"] == 0
    assert result["denials_recorded"] == 0
    assert (
        db_session.exec(
            select(EntityRelationship).where(col(EntityRelationship.project_id) == project.id)
        ).all()
        == []
    )
    assert (
        db_session.exec(
            select(OntologyRelationshipContribution).where(
                col(OntologyRelationshipContribution.project_id) == project.id
            )
        ).all()
        == []
    )


def test_persist_document_extraction_parks_bind_failed_relations(
    db_session: Session, project: Project
) -> None:
    """Relations that parse but fail BINDING are pipeline data: each drop is
    parked as a raw observation (predicate as the observation name, verbatim
    payload + failure reason) and the funnel splits the two failure classes.
    Regression: drops were counter-only, so failing predicates were invisible
    and unrecoverable without a new LLM extraction."""
    from backend.core.ontology.extraction.single_pass import persist_document_extraction
    from backend.models.knowledge.ontology_resolution_observations import (
        OntologyRawObservation,
    )
    from backend.modules.ontology.foundry.records import RecordRelation

    _seed_types(db_session, project)
    db_session.commit()

    document_id = _make_document(db_session, project)
    extraction = DocumentExtraction(
        document_id=str(document_id),
        records=[
            EntityRecord(record_id="p1", canonical_name="Jane Roe", entity_type="person"),
            EntityRecord(record_id="o1", canonical_name="Acme Corp", entity_type="organization"),
        ],
        relations=[
            # No relationship type matches this predicate -> predicate_unresolved.
            RecordRelation(
                subject_record_id="p1",
                predicate="orbits",
                object_record_id="o1",
                polarity="asserted",
                evidence_context="Jane orbits Acme.",
            ),
            # Subject record id never bound to an entity -> endpoint_unbound.
            RecordRelation(
                subject_record_id="ghost",
                predicate="employed_by",
                object_record_id="o1",
                polarity="asserted",
                evidence_context="Ghost works at Acme.",
            ),
        ],
        extractor={"kind": "test", "model": "fake"},
    )
    result = persist_document_extraction(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        document_id=document_id,
        extraction=extraction,
        embedding=None,
        project_relationships=True,
    )
    db_session.commit()

    funnel = result["funnel"]
    assert funnel["relations_dropped_unbound"] == 1
    assert funnel["relations_dropped_unresolved"] == 1
    assert funnel["edges_created"] == 0

    observations = db_session.exec(
        select(OntologyRawObservation).where(
            col(OntologyRawObservation.source_asset_id) == document_id,
            col(OntologyRawObservation.observation_kind).in_(
                ["relation_predicate_unresolved", "relation_endpoint_unbound"]
            ),
        )
    ).all()
    by_kind = {obs.observation_kind: obs for obs in observations}
    assert set(by_kind) == {
        "relation_predicate_unresolved",
        "relation_endpoint_unbound",
    }
    unresolved = by_kind["relation_predicate_unresolved"]
    assert unresolved.raw_name == "orbits"
    assert unresolved.raw_value["reason"] == "predicate_unresolved"
    assert unresolved.raw_value["subject_entity_type"] == "person"
    unbound = by_kind["relation_endpoint_unbound"]
    assert unbound.raw_value["subject_record_id"] == "ghost"
    assert unbound.raw_value["subject_entity_id"] is None

    # Replace semantics: a re-extraction supersedes the document's previous
    # drop set instead of appending duplicates (corpus re-runs must not grow
    # the parked queue unboundedly).
    persist_document_extraction(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        document_id=document_id,
        extraction=extraction,
        embedding=None,
        project_relationships=True,
    )
    db_session.commit()
    after_rerun = db_session.exec(
        select(OntologyRawObservation).where(
            col(OntologyRawObservation.source_asset_id) == document_id,
            col(OntologyRawObservation.observation_kind).in_(
                ["relation_predicate_unresolved", "relation_endpoint_unbound"]
            ),
        )
    ).all()
    assert len(after_rerun) == 2


def test_persist_document_extraction_writes_full_provenance_and_converges(
    db_session: Session, project: Project
) -> None:
    """Document extraction writes the FULL provenance contract per entity:
    entity_document_contributions (re-run attribution), ontology_entity_
    contributions (source facts), a document->entity lineage edge, and
    ontology_property_provenance per resolved property. Re-extracting the same
    document after cleanup must CONVERGE: identical row counts and stable
    mention_count, never inflation (regression: none of these were written, so
    cleanup no-oped and every pass inflated the graph)."""
    from backend.core.ontology.extraction.single_pass import persist_document_extraction
    from backend.core.ontology.provenance.contributions import (
        cleanup_document_entity_contributions,
    )
    from backend.models.assets.edges import AssetEdge
    from backend.models.knowledge.entity_document_contributions import (
        EntityDocumentContribution,
    )
    from backend.models.knowledge.ontology_entity_contributions import (
        OntologyEntityContribution,
    )
    from backend.models.knowledge.ontology_property_provenance import (
        OntologyPropertyProvenance,
    )
    from backend.modules.ontology import create_relationship_type
    from backend.modules.ontology.foundry.records import RecordRelation

    _seed_types(db_session, project)
    create_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="employed_by",
        display_name="Employed By",
        from_entity_type="person",
        to_entity_type="organization",
        cardinality="many_to_one",
        description="A person is employed by an organization.",
    )
    # 'state' must be a defined property on the type for the value to bind.
    from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition

    org_def = db_session.exec(
        select(EntityTypeDefinition).where(
            col(EntityTypeDefinition.project_id) == project.id,
            col(EntityTypeDefinition.name) == "organization",
        )
    ).one()
    org_def.properties = [{"name": "state", "type": "string"}]
    db_session.add(org_def)
    db_session.commit()

    document_id = _make_document(db_session, project)

    def _extraction() -> DocumentExtraction:
        return DocumentExtraction(
            document_id=str(document_id),
            records=[
                EntityRecord(record_id="p1", canonical_name="Jane Roe", entity_type="person"),
                EntityRecord(
                    record_id="o1",
                    canonical_name="Acme Corp",
                    entity_type="organization",
                    attributes={"state": "WI"},
                ),
            ],
            relations=[
                RecordRelation(
                    subject_record_id="p1",
                    predicate="employed_by",
                    object_record_id="o1",
                    polarity="asserted",
                    evidence_context="Jane works at Acme.",
                ),
            ],
            extractor={"kind": "test", "model": "fake"},
        )

    def _counts() -> dict[str, int]:
        doc_contribs = db_session.exec(
            select(EntityDocumentContribution).where(
                col(EntityDocumentContribution.document_id) == document_id
            )
        ).all()
        return {
            "entity_doc_contribs": sum(1 for r in doc_contribs if r.entity_id),
            "rel_doc_contribs": sum(1 for r in doc_contribs if r.relationship_id),
            "source_facts": len(
                db_session.exec(
                    select(OntologyEntityContribution).where(
                        col(OntologyEntityContribution.source_asset_id) == document_id
                    )
                ).all()
            ),
            "lineage_edges": len(
                db_session.exec(
                    select(AssetEdge).where(
                        col(AssetEdge.upstream_id) == document_id,
                        col(AssetEdge.downstream_kind) == AssetKind.ENTITY.value,
                    )
                ).all()
            ),
            "property_provenance": len(
                db_session.exec(
                    select(OntologyPropertyProvenance).where(
                        col(OntologyPropertyProvenance.document_id) == document_id
                    )
                ).all()
            ),
            "entities": len(
                db_session.exec(
                    select(Entity).where(
                        col(Entity.project_id) == project.id,
                        col(Entity.archived_at).is_(None),
                    )
                ).all()
            ),
            "edges": len(
                db_session.exec(
                    select(EntityRelationship).where(
                        col(EntityRelationship.project_id) == project.id
                    )
                ).all()
            ),
        }

    persist_document_extraction(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        document_id=document_id,
        extraction=_extraction(),
        embedding=None,
        project_relationships=True,
    )
    db_session.commit()

    first = _counts()
    assert first["entity_doc_contribs"] == 2
    assert first["rel_doc_contribs"] == 1
    assert first["source_facts"] == 2
    assert first["lineage_edges"] == 2
    # one canonical_name claim per entity + the bound state property
    assert first["property_provenance"] == 3
    assert first["edges"] == 1

    # Convergent re-run: cleanup (what materialize_entities does first), then
    # re-persist the same extraction.
    cleanup_document_entity_contributions(
        db_session,
        project_id=project.id,
        document_id=document_id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    persist_document_extraction(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        document_id=document_id,
        extraction=_extraction(),
        embedding=None,
        project_relationships=True,
    )
    db_session.commit()

    second = _counts()
    assert second == first
    # mention counts stay stable across the cleanup/re-persist cycle
    for entity in db_session.exec(
        select(Entity).where(
            col(Entity.project_id) == project.id, col(Entity.archived_at).is_(None)
        )
    ).all():
        assert entity.mention_count == 1


def _relation_with_window(**qualifiers: str):
    from backend.modules.ontology.foundry.records import RecordRelation

    return RecordRelation(
        subject_record_id="p1",
        predicate="employed_by",
        object_record_id="o1",
        polarity="asserted",
        evidence_context="Jane worked at Acme from 2019 to 2022.",
        qualifiers=qualifiers,
    )


def _persist(db_session, project, envelope, bound, document_id, relations):
    extraction = DocumentExtraction(document_id="d", relations=relations)
    result = persist_extracted_relationships(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        document_id=document_id,
        extraction=extraction,
        bound_by_record_id=bound,
        projection_envelope=envelope,
        embedding=None,
    )
    db_session.commit()
    return result


def test_time_qualifiers_stamp_the_edge_interval(db_session: Session, project: Project) -> None:
    """'from 2019 to 2022' in a document becomes a valid-time window on the
    edge, so document-sourced facts join tabular ones on the same axis."""
    from datetime import datetime, timezone

    envelope, bound, person, org, document_id = _setup_employment(db_session, project)
    _persist(
        db_session,
        project,
        envelope,
        bound,
        document_id,
        [_relation_with_window(valid_from="2019", valid_to="2022")],
    )

    edge = _edges(db_session, person, org)[0]
    assert edge.valid_from == datetime(2019, 1, 1, tzinfo=timezone.utc)
    assert edge.valid_to == datetime(2022, 12, 31, 23, 59, 59, 999999, tzinfo=timezone.utc)


def test_since_style_qualifier_sets_only_the_stated_side(
    db_session: Session, project: Project
) -> None:
    from datetime import datetime, timezone

    envelope, bound, person, org, document_id = _setup_employment(db_session, project)
    _persist(
        db_session,
        project,
        envelope,
        bound,
        document_id,
        [_relation_with_window(valid_from="2015")],
    )

    edge = _edges(db_session, person, org)[0]
    assert edge.valid_from == datetime(2015, 1, 1, tzinfo=timezone.utc)
    assert edge.valid_to is None


def test_unparseable_or_inverted_windows_stamp_nothing_but_lose_nothing(
    db_session: Session, project: Project
) -> None:
    """Extraction input is noisy prose: a garbage or inverted window must
    not fail the document or stamp wrong bounds - and the raw qualifier
    still lands in edge properties/triage, so nothing is dropped."""
    envelope, bound, person, org, document_id = _setup_employment(db_session, project)
    _persist(
        db_session,
        project,
        envelope,
        bound,
        document_id,
        [_relation_with_window(valid_from="the early days", valid_to="recently")],
    )
    edge = _edges(db_session, person, org)[0]
    assert edge.valid_from is None and edge.valid_to is None

    _persist(
        db_session,
        project,
        envelope,
        bound,
        document_id,
        [_relation_with_window(valid_from="2024", valid_to="2020")],
    )
    edge = _edges(db_session, person, org)[0]
    assert edge.valid_from is None and edge.valid_to is None


def test_extraction_prompt_states_the_time_qualifier_rule() -> None:
    from backend.modules.ontology.foundry.records_prompts import (
        entity_record_system_prompt,
    )

    prompt = entity_record_system_prompt()
    assert "valid_from" in prompt and "valid_to" in prompt
    assert "Never guess dates" in prompt
    # The shape must be stated (qualifiers object) and the output contract
    # must name the key, or a model emitting top-level valid_from gets
    # silently eaten by extra="ignore" and the feature never fires.
    assert "qualifiers" in prompt
    assert "`qualifiers` (an object" in prompt
