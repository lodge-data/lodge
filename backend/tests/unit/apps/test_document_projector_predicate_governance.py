"""Predicate governance in the live document relationship projector."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.relationship_type_definitions import (
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.document_projectors.relationship import (
    document_relationship_projector_id,
    document_relationship_write_scope,
    project_document_declared_relationship,
)
from backend.modules.ontology.projection.contract import (
    ProjectionContractError,
    start_projection_run,
)


def _setup(db_session: Session, project: Project) -> tuple[Entity, Entity, object]:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Predicate source",
        source_path="/docs/predicate-source.txt",
        mime_type="text/plain",
        processing_status="complete",
    )
    db_session.add(document)
    db_session.flush()
    chunk = DocumentChunk(
        document_id=document.id, chunk_index=0, content="Person works at Org.", token_count=4
    )
    db_session.add(chunk)
    person = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Mark Millbrook",
        aliases=[],
        properties={},
    )
    org = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Acme Health",
        aliases=[],
        properties={},
    )
    db_session.add_all([person, org])
    db_session.flush()
    _run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        trigger_kind="test",
        projector_id=document_relationship_projector_id(document.id),
        write_scope=document_relationship_write_scope(document.id),
    )
    return person, org, envelope


def _employed_by_definition(project: Project) -> RelationshipTypeDefinition:
    return RelationshipTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="employed_by",
        display_name="Employed By",
        from_entity_type="person",
        to_entity_type="organization",
        cardinality="many_to_one",
        predicate_aliases=["works at", "works for"],
    )


def test_no_vocabulary_passes_surface_predicate_through(
    db_session: Session, project: Project
) -> None:
    person, org, envelope = _setup(db_session, project)

    projected = project_document_declared_relationship(
        db_session,
        project_id=project.id,
        from_entity_id=person.id,
        to_entity_id=org.id,
        relationship_type="Works At",
        projection_envelope=envelope,
    )

    # No governed vocabulary -> stored verbatim, no resolution tag.
    assert projected.relationship.relationship_type == "Works At"
    assert "__predicate_resolution__" not in (projected.relationship.properties or {})
    assert projected.contribution.relationship_type == "Works At"


def test_alias_match_canonicalizes_and_tags(db_session: Session, project: Project) -> None:
    db_session.add(_employed_by_definition(project))
    db_session.flush()
    person, org, envelope = _setup(db_session, project)

    projected = project_document_declared_relationship(
        db_session,
        project_id=project.id,
        from_entity_id=person.id,
        to_entity_id=org.id,
        relationship_type="Works At",
        projection_envelope=envelope,
    )

    assert projected.relationship.relationship_type == "employed_by"
    assert projected.contribution.relationship_type == "employed_by"
    tag = projected.relationship.properties["__predicate_resolution__"]
    assert tag == {
        "surface": "Works At",
        "governed_type": "employed_by",
        "outcome": "resolved_via_alias",
    }


def test_surface_variants_dedup_to_one_contribution(db_session: Session, project: Project) -> None:
    db_session.add(_employed_by_definition(project))
    db_session.flush()
    person, org, envelope = _setup(db_session, project)

    first = project_document_declared_relationship(
        db_session,
        project_id=project.id,
        from_entity_id=person.id,
        to_entity_id=org.id,
        relationship_type="works for",
        evidence_summary="chunk a",
        projection_envelope=envelope,
    )
    second = project_document_declared_relationship(
        db_session,
        project_id=project.id,
        from_entity_id=person.id,
        to_entity_id=org.id,
        relationship_type="employed_by",
        evidence_summary="chunk a",
        projection_envelope=envelope,
    )

    # Different surface predicates ("works for" vs "employed_by") for the
    # same governed type + endpoints + source collapse to one contribution.
    assert first.contribution.id == second.contribution.id
    assert second.contribution.relationship_type == "employed_by"


def test_unmapped_predicate_is_rejected_when_vocabulary_exists(
    db_session: Session, project: Project
) -> None:
    db_session.add(_employed_by_definition(project))
    db_session.flush()
    person, org, envelope = _setup(db_session, project)

    with pytest.raises(ProjectionContractError, match="governed relationship vocabulary"):
        project_document_declared_relationship(
            db_session,
            project_id=project.id,
            from_entity_id=person.id,
            to_entity_id=org.id,
            relationship_type="testified_against",
            projection_envelope=envelope,
        )
