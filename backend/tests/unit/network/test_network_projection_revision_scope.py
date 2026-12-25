"""Network projection must only use active graph revisions."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.unit.network.network_graph_projection_helpers import *  # noqa: F403


def test_materialization_ignores_inactive_revision_pointer(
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
        archived_at=datetime.now(timezone.utc),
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
        status=GRAPH_REVISION_INACTIVE,
        source_kind="test",
        metadata_json={},
    )
    db_session.add_all([relationship, revision])
    db_session.flush()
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
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    edge_rows = db_session.exec(
        select(NetworkGraphProjectionEdge).where(
            col(NetworkGraphProjectionEdge.projection_id) == projection.id
        )
    ).all()
    assert projection.metadata_json["active_entity_graph_revision_id"] is None
    assert projection.metadata_json["source_revision_manifest_id"] is None
    assert edge_rows == []
