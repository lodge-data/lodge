"""Curation flywheel: alias learning + the rebind sweep close the loop."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.ontology_resolution_observations import (
    RESOLUTION_RESOLVED,
    RESOLUTION_UNRESOLVED,
    OntologyRawObservation,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology import create_relationship_type, create_type_definition
from backend.modules.ontology.vocabulary_resolution.alias_learning import (
    learn_alias_for_bind,
)
from backend.modules.ontology.vocabulary_resolution.rebind_sweep import run_rebind_sweep


def _seed_vocab(db_session: Session, project: Project) -> None:
    for name in ("person", "organization"):
        create_type_definition(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name.title(),
            description=f"A {name}.",
        )
    create_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="leads",
        display_name="Leads",
        from_entity_type="*",
        to_entity_type="*",
        cardinality="many_to_many",
        description="A person leads an organization.",
    )
    db_session.commit()


def _make_doc(db_session: Session, project: Project) -> uuid.UUID:
    doc = Document(
        title="flywheel-test",
        source_path=f"/fw/{uuid.uuid4()}",
        mime_type="text/plain",
        project_id=project.id,
        tenant_id=project.tenant_id,
        processing_status="complete",
        chunk_count=0,
    )
    db_session.add(doc)
    db_session.flush()
    return doc.id


def _make_entity(
    db_session: Session, project: Project, name: str, entity_type: str
) -> Entity:
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[name],
        properties={},
        mention_count=1,
        source_documents=[],
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def _park_drop(
    db_session: Session,
    project: Project,
    document_id: uuid.UUID,
    *,
    predicate: str,
    subject: Entity,
    obj: Entity,
) -> OntologyRawObservation:
    observation = OntologyRawObservation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        observation_kind="relation_predicate_unresolved",
        raw_name=predicate,
        normalized_name=predicate,
        raw_value={
            "reason": "predicate_unresolved",
            "predicate": predicate,
            "subject_record_id": "r1",
            "object_record_id": "r2",
            "subject_entity_id": str(subject.id),
            "subject_entity_type": subject.entity_type,
            "object_entity_id": str(obj.id),
            "object_entity_type": obj.entity_type,
            "polarity": "asserted",
            "evidence_context": f"{subject.canonical_name} {predicate} {obj.canonical_name}",
        },
        context="evidence",
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document_id,
        resolution_status=RESOLUTION_UNRESOLVED,
    )
    db_session.add(observation)
    db_session.flush()
    return observation


def test_learn_alias_for_bind_appends_and_dedupes(
    db_session: Session, project: Project
) -> None:
    _seed_vocab(db_session, project)

    learned = learn_alias_for_bind(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        observation_kind="relation_predicate_unresolved",
        surface="pastor_of",
        canonical_name="leads",
    )
    db_session.commit()
    assert learned is True
    row = db_session.exec(
        select(RelationshipTypeDefinition).where(
            col(RelationshipTypeDefinition.project_id) == project.id,
            col(RelationshipTypeDefinition.name) == "leads",
        )
    ).one()
    assert "pastor_of" in (row.predicate_aliases or [])

    # Dedupe: binding the same surface again writes nothing.
    assert (
        learn_alias_for_bind(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            observation_kind="relation_predicate_unresolved",
            surface="Pastor Of",
            canonical_name="leads",
        )
        is False
    )
    # Surface == target name: no self-alias.
    assert (
        learn_alias_for_bind(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            observation_kind="relation_predicate_unresolved",
            surface="leads",
            canonical_name="leads",
        )
        is False
    )
    # Unknown canonical target: no-op.
    assert (
        learn_alias_for_bind(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            observation_kind="relation_predicate_unresolved",
            surface="whatever",
            canonical_name="nope",
        )
        is False
    )


def test_rebind_sweep_projects_parked_relations_without_llm(
    db_session: Session, project: Project
) -> None:
    """The flywheel demo: teach 'pastor_of' as an alias of 'leads' -> the
    parked relation drop becomes an edge with zero LLM spend, and the sweep is
    idempotent."""
    _seed_vocab(db_session, project)
    document_id = _make_doc(db_session, project)
    pastor = _make_entity(db_session, project, "Fr. John", "person")
    parish = _make_entity(db_session, project, "St. James", "organization")
    observation = _park_drop(
        db_session, project, document_id, predicate="pastor_of", subject=pastor, obj=parish
    )
    payload = dict(observation.raw_value or {})
    payload["evidence_locator"] = {"page_number": 2}
    observation.raw_value = payload
    db_session.commit()

    # Before the alias exists, the sweep binds nothing.
    report = run_rebind_sweep(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    db_session.commit()
    assert report.rebound == 0
    assert report.edges_created == 0

    learn_alias_for_bind(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        observation_kind="relation_predicate_unresolved",
        surface="pastor_of",
        canonical_name="leads",
    )
    db_session.commit()

    report = run_rebind_sweep(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    db_session.commit()
    assert report.rebound == 1
    assert report.edges_created == 1
    assert report.documents_touched == 1

    edge = db_session.exec(
        select(EntityRelationship).where(
            col(EntityRelationship.from_entity_id) == pastor.id,
            col(EntityRelationship.to_entity_id) == parish.id,
        )
    ).one()
    assert edge.relationship_type == "leads"
    contribution = db_session.exec(
        select(OntologyRelationshipContribution).where(
            col(OntologyRelationshipContribution.project_id) == project.id,
            col(OntologyRelationshipContribution.relationship_id) == edge.id,
        )
    ).one()
    assert contribution.evidence_locator == {"page_number": 2}

    db_session.refresh(observation)
    assert observation.resolution_status == RESOLUTION_RESOLVED
    assert observation.projection_outcome == "projected"
    assert observation.recovered_projection_run_id is not None

    # Idempotent: a second sweep scans nothing new and creates nothing.
    again = run_rebind_sweep(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    db_session.commit()
    assert again.observations_scanned == 0
    assert (
        len(
            db_session.exec(
                select(EntityRelationship).where(
                    col(EntityRelationship.project_id) == project.id
                )
            ).all()
        )
        == 1
    )


def test_rebind_sweep_missing_endpoint_is_categorical_skip(
    db_session: Session, project: Project
) -> None:
    _seed_vocab(db_session, project)
    document_id = _make_doc(db_session, project)
    pastor = _make_entity(db_session, project, "Fr. John", "person")
    parish = _make_entity(db_session, project, "St. James", "organization")
    observation = _park_drop(
        db_session, project, document_id, predicate="pastor_of", subject=pastor, obj=parish
    )
    learn_alias_for_bind(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        observation_kind="relation_predicate_unresolved",
        surface="pastor_of",
        canonical_name="leads",
    )
    # The object entity vanished since parking.
    db_session.delete(parish)
    db_session.commit()

    report = run_rebind_sweep(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    db_session.commit()
    assert report.skipped_missing_endpoint == 1
    assert report.edges_created == 0
    db_session.refresh(observation)
    assert observation.projection_outcome == "skipped_missing_endpoint"
