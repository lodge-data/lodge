"""Relationship audits must ignore stale graph revision pointers."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlmodel import Session

from backend.models.knowledge.entities import ARCHIVE_REASON_MERGE, Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.relationships import relationship_payload


def test_relationship_audit_ignores_inactive_revision_pointer(
    db_session: Session,
    project: Project,
) -> None:
    canonical = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada Lovelace",
    )
    archived_member = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="A. Lovelace",
        archived_at=datetime.now(timezone.utc),
        archived_reason=ARCHIVE_REASON_MERGE,
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Lovelace Lab",
    )
    db_session.add_all([canonical, archived_member, target])
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=archived_member.id,
        to_entity_id=target.id,
        relationship_type="works_at",
    )
    definition = RelationshipTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="works_at",
        display_name="Works at",
        from_entity_type="person",
        to_entity_type="organization",
        cardinality="many_to_many",
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_INACTIVE,
        source_kind="test",
    )
    db_session.add_all([relationship, definition, revision])
    db_session.flush()
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=archived_member.id,
            membership_status="merged",
        )
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()

    payload = relationship_payload(db_session, project, limit=10, sample_size=3)

    assert payload["integrity"]["archived_endpoint_edges"] == 1
    assert payload["integrity"]["raw_archived_endpoint_edges"] == 1
    assert payload["integrity"]["revision_recovered_archived_endpoint_edges"] == 0
    assert payload["integrity"]["revision_recovery_status"] == "not_recovered"
