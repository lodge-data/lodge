"""Revision-aware ontology relationship read-model coverage.

Nothing here is restricted, so every edge and property is readable and the
assertions are about revision pointers only.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.read_models.revision import (
    active_entity_graph_revision_id_for_project,
    canonical_endpoint_ids_for_relationship,
)
from backend.modules.ontology.read_models.service import (
    relationship_read_model,
    relationship_read_models_for_entity,
)


def test_relationship_read_model_uses_active_revision_endpoints(
    db_session: Session,
    project: Project,
) -> None:
    canonical, merged, target, relationship = _seed_revision_relationship(db_session, project)

    rows = relationship_read_models_for_entity(
        db_session,
        canonical.id,
    )
    merged_rows = relationship_read_models_for_entity(
        db_session,
        merged.id,
    )
    detail = relationship_read_model(
        db_session,
        relationship,
        current_entity_id=canonical.id,
    )

    assert [row["id"] for row in rows] == [str(relationship.id)]
    assert [row["id"] for row in merged_rows] == [str(relationship.id)]
    for row in (rows[0], merged_rows[0], detail):
        assert row["from_entity_id"] == str(canonical.id)
        assert row["to_entity_id"] == str(target.id)
        assert row["raw_from_entity_id"] == str(merged.id)
        assert row["from_entity"] == {
            "id": str(canonical.id),
            "name": "Ada Lovelace",
            "entity_type": "person",
        }
        assert row["to_entity"] == {
            "id": str(target.id),
            "name": "Lovelace Lab",
            "entity_type": "organization",
        }
        assert row["direction"] == "outgoing"
        assert row["entity_id"] == str(target.id)
        assert row["entity_name"] == "Lovelace Lab"
        assert row["entity_type"] == "organization"


def test_relationship_read_model_ignores_inactive_revision_pointer(
    db_session: Session,
    project: Project,
) -> None:
    canonical, merged, _target, relationship = _seed_revision_relationship(
        db_session,
        project,
        revision_status=GRAPH_REVISION_INACTIVE,
    )

    rows = relationship_read_models_for_entity(
        db_session,
        canonical.id,
    )
    detail = relationship_read_model(
        db_session,
        relationship,
        current_entity_id=canonical.id,
    )

    assert (
        active_entity_graph_revision_id_for_project(
            db_session,
            project_id=project.id,
        )
        is None
    )
    assert canonical_endpoint_ids_for_relationship(db_session, relationship) == (
        merged.id,
        relationship.to_entity_id,
    )
    assert rows == []
    assert detail["from_entity_id"] == str(merged.id)
    assert detail["to_entity_id"] == str(relationship.to_entity_id)
    assert "raw_from_entity_id" not in detail
    assert "direction" not in detail


def _seed_revision_relationship(
    db_session: Session,
    project: Project,
    *,
    revision_status: str = GRAPH_REVISION_ACTIVE,
) -> tuple[Entity, Entity, Entity, EntityRelationship]:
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
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=merged.id,
        to_entity_id=target.id,
        relationship_type="works_at",
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=revision_status,
        source_kind="test",
    )
    db_session.add_all([relationship, revision])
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
                canonical_entity_id=target.id,
                member_entity_id=target.id,
                membership_status="active",
            ),
        ]
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()
    return canonical, merged, target, relationship
