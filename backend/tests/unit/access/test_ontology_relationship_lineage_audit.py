from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.relationships import relationship_payload


def test_relationship_audit_reports_evidence_locator_as_lineage(
    db_session: Session,
    project: Project,
) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Katherine Johnson",
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="NASA",
    )
    db_session.add_all([source, target])
    db_session.flush()

    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="worked_at",
    )
    definition = RelationshipTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="worked_at",
        display_name="Worked at",
        from_entity_type="person",
        to_entity_type="organization",
        cardinality="many_to_many",
    )
    db_session.add_all([relationship, definition])
    db_session.flush()

    db_session.add(
        OntologyRelationshipContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=project.id,
            contribution_key="doc-a",
            relationship_type="worked_at",
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_id=relationship.id,
            evidence_locator={"kind": "document_span", "start": 0},
            status="active",
        )
    )
    db_session.commit()

    payload = relationship_payload(db_session, project, limit=10, sample_size=0)
    support = payload["support_distribution"]
    summary = payload["contributions_by_projector_and_type"][0]

    assert support["supported_edges_with_source_locator"] == 0
    assert support["supported_edges_with_evidence_locator"] == 1
    assert support["supported_edges_with_lineage_locator"] == 1
    assert summary["source_located"] == 0
    assert summary["evidence_located"] == 1
    assert summary["lineage_located"] == 1
