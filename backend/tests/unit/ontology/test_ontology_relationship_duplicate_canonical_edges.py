"""Canonical relationship duplicate audit coverage."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.relationships import relationship_payload


def test_relationship_audit_counts_duplicate_canonical_edges_after_revision(
    db_session: Session,
    project: Project,
) -> None:
    canonical = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada Lovelace",
    )
    merged = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="A. Lovelace",
        archived_at=datetime.now(timezone.utc),
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Lovelace Lab",
    )
    db_session.add_all([canonical, merged, target])
    db_session.flush()
    db_session.add_all(
        [
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=canonical.id,
                to_entity_id=target.id,
                relationship_type="works_at",
            ),
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=merged.id,
                to_entity_id=target.id,
                relationship_type="works_at",
            ),
            RelationshipTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="works_at",
                display_name="Works at",
                from_entity_type="person",
                to_entity_type="organization",
                cardinality="many_to_many",
            ),
        ]
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
    )
    db_session.add(revision)
    db_session.flush()
    db_session.add_all(
        [
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical.id,
                member_entity_id=merged.id,
                membership_status="merged",
            ),
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical.id,
                member_entity_id=canonical.id,
                membership_status="active",
            ),
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=target.id,
                member_entity_id=target.id,
                membership_status="active",
            ),
        ]
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()

    payload = relationship_payload(db_session, project, limit=10, sample_size=3)

    assert payload["totals"]["relationships"] == 2
    assert payload["integrity"]["duplicate_canonical_relationship_groups"] == 1
    assert payload["integrity"]["duplicate_canonical_relationship_edges"] == 1
    assert payload["integrity"]["canonical_self_loop_edges"] == 0
