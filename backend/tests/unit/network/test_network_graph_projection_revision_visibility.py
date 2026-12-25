"""Revision-visible entity tests for network graph projection."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlmodel import Session, col, select

import backend.core.network.projections as projection_cache
from backend.core.network.projections import materialize_network_graph_projection
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)


def test_projection_excludes_revision_merged_member_without_physical_archive(
    db_session: Session,
    project: Project,
) -> None:
    canonical = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada",
        mention_count=10,
    )
    merged = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada duplicate",
        mention_count=1,
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Lovelace Lab",
        mention_count=2,
    )
    db_session.add_all([canonical, merged, target])
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=merged.id,
        to_entity_id=target.id,
        relationship_type="works_at",
        properties={},
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
        metadata_json={},
    )
    db_session.add_all([relationship, revision])
    db_session.flush()
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=merged.id,
            membership_status="merged",
        )
    )
    db_session.commit()

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    node_rows = db_session.exec(
        select(NetworkGraphProjectionNode).where(
            col(NetworkGraphProjectionNode.projection_id) == projection.id
        )
    ).all()
    edge_row = db_session.exec(
        select(NetworkGraphProjectionEdge).where(
            col(NetworkGraphProjectionEdge.projection_id) == projection.id
        )
    ).one()
    assert {row.entity_id for row in node_rows} == {canonical.id, target.id}
    assert edge_row.relationship_id == relationship.id
    assert edge_row.from_entity_id == canonical.id
    assert edge_row.to_entity_id == target.id

    before_signature = projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    merged.updated_at = datetime.now(timezone.utc)
    db_session.add(merged)
    db_session.commit()

    after_signature = projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    # Freshness counts every live source row, so the touch asks for a rebuild,
    # and the rebuild still draws only the canonical entity.
    assert after_signature != before_signature
    rebuilt = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    assert set(
        db_session.exec(
            select(NetworkGraphProjectionNode.entity_id).where(
                col(NetworkGraphProjectionNode.projection_id) == rebuilt.id
            )
        ).all()
    ) == {canonical.id, target.id}
