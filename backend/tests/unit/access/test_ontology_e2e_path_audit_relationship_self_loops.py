"""Canonical self-loop guards for ontology relationship audits."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.relationships import (
    add_relationship_findings,
    relationship_payload,
)


def test_relationship_audit_flags_revision_canonical_self_loop_edges(
    db_session: Session,
    project: Project,
) -> None:
    canonical = _entity(project, name="Ada Lovelace")
    merged = _entity(
        project,
        name="A. Lovelace",
        archived_at=datetime.now(timezone.utc),
    )
    db_session.add_all([canonical, merged])
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=merged.id,
        to_entity_id=canonical.id,
        relationship_type="same_person_collaboration",
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
    )
    db_session.add_all(
        [
            relationship,
            _relationship_definition(project),
            revision,
            _relationship_contribution(project, relationship, merged, canonical),
        ]
    )
    db_session.flush()
    db_session.add_all(
        [
            _membership(project, revision, canonical=canonical, member=merged),
            _membership(project, revision, canonical=canonical, member=canonical),
        ]
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()

    payload = relationship_payload(db_session, project, limit=10, sample_size=3)
    findings: list[dict[str, object]] = []
    add_relationship_findings(findings, payload)

    assert payload["integrity"]["canonical_self_loop_edges"] == 1
    assert findings == [
        {
            "severity": "error",
            "code": "canonical_self_loop_edges",
            "message": "Canonical relationships failed an integrity check.",
            "count": 1,
        }
    ]


def _entity(
    project: Project,
    *,
    name: str,
    archived_at: datetime | None = None,
) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        archived_at=archived_at,
    )


def _relationship_definition(project: Project) -> RelationshipTypeDefinition:
    return RelationshipTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="same_person_collaboration",
        display_name="Same person collaboration",
        from_entity_type="person",
        to_entity_type="person",
        cardinality="many_to_many",
    )


def _relationship_contribution(
    project: Project,
    relationship: EntityRelationship,
    source: Entity,
    target: Entity,
) -> OntologyRelationshipContribution:
    return OntologyRelationshipContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="document",
        source_asset_id=project.id,
        contribution_key="doc-self-loop",
        relationship_type=relationship.relationship_type,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_id=relationship.id,
        evidence_locator={"kind": "document_span", "start": 0},
        status="active",
    )


def _membership(
    project: Project,
    revision: EntityGraphRevision,
    *,
    canonical: Entity,
    member: Entity,
) -> EntityGraphRevisionMembership:
    return EntityGraphRevisionMembership(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_id=revision.id,
        canonical_entity_id=canonical.id,
        member_entity_id=member.id,
        membership_status="merged" if canonical.id != member.id else "active",
    )
