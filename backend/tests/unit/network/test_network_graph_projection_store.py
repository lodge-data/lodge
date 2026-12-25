"""Network graph projection store tests."""

from __future__ import annotations

from sqlmodel import Session, col, select

from backend.core.network.projections import materialize_network_graph_projection
from backend.core.network.projections.store import invalidate_network_graph_projection_cache
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.tests.unit.network.network_graph_projection_helpers import _seed_graph


def test_projection_invalidation_preserves_cache_child_rows(
    db_session: Session,
    project: Project,
) -> None:
    _seed_graph(db_session, project)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    projection_id = projection.id

    invalidated = invalidate_network_graph_projection_cache(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    assert invalidated == 1
    db_session.expire_all()
    invalidated_projection = db_session.get(NetworkGraphProjection, projection_id)
    assert invalidated_projection is not None
    assert invalidated_projection.metadata_json["active_entity_graph_revision_id"] == (
        "__invalidated__"
    )
    assert "network_projection_invalidated_at" in invalidated_projection.metadata_json
    assert (
        db_session.exec(
            select(NetworkGraphProjectionNode).where(
                col(NetworkGraphProjectionNode.projection_id) == projection_id
            )
        ).first()
        is not None
    )
    assert (
        db_session.exec(
            select(NetworkGraphProjectionEdge).where(
                col(NetworkGraphProjectionEdge.projection_id) == projection_id
            )
        ).first()
        is not None
    )


def test_projection_invalidation_marks_target_project_projections_setwise(
    db_session: Session,
    project: Project,
) -> None:
    other_project = Project(name="Other projection project", owner_id=project.owner_id)
    db_session.add(other_project)
    db_session.flush()
    target_projection_a = _projection(project)
    target_projection_b = _projection(project)
    other_projection = _projection(other_project)
    db_session.add_all([target_projection_a, target_projection_b, other_projection])
    db_session.flush()
    for projection in (target_projection_a, target_projection_b, other_projection):
        _add_drawn_rows(db_session, projection)
    db_session.flush()

    invalidated = invalidate_network_graph_projection_cache(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    assert invalidated == 2
    db_session.expire_all()
    for projection in (target_projection_a, target_projection_b):
        invalidated_projection = db_session.get(NetworkGraphProjection, projection.id)
        assert invalidated_projection is not None
        assert invalidated_projection.metadata_json["active_entity_graph_revision_id"] == (
            "__invalidated__"
        )
        assert _node_count(db_session, projection) == 1
        assert _edge_count(db_session, projection) == 1
    assert db_session.get(NetworkGraphProjection, other_projection.id) is not None
    assert _node_count(db_session, other_projection) == 1
    assert _edge_count(db_session, other_projection) == 1


def test_branch_invalidation_does_not_mutate_main_projection(
    db_session: Session,
    project: Project,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="projection-invalidation-branch",
    )
    main_projection = _projection(project)
    db_session.add_all([branch, main_projection])
    db_session.commit()
    with project_branch_scope(branch.id):
        branch_projection = _projection(project)
        branch_projection.project_branch_id = branch.id
        db_session.add(branch_projection)
        db_session.commit()
        branch_projection_id = branch_projection.id
    main_projection_id = main_projection.id

    with project_branch_scope(branch.id):
        invalidated = invalidate_network_graph_projection_cache(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        db_session.commit()

    assert invalidated == 1
    db_session.expire_all()
    main = db_session.exec(
        select(NetworkGraphProjection)
        .where(col(NetworkGraphProjection.id) == main_projection_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    branch_copy = db_session.exec(
        select(NetworkGraphProjection)
        .where(col(NetworkGraphProjection.id) == branch_projection_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert "active_entity_graph_revision_id" not in main.metadata_json
    assert branch_copy.metadata_json["active_entity_graph_revision_id"] == "__invalidated__"


def _projection(project: Project) -> NetworkGraphProjection:
    return NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        graph_signature=f"signature-{project.id}",
        layout_algorithm="test-layout",
        node_count=1,
        edge_count=1,
    )


def _add_drawn_rows(session: Session, projection: NetworkGraphProjection) -> None:
    """One node and one edge, drawn from a real entity and relationship."""
    entity = Entity(
        tenant_id=projection.tenant_id,
        project_id=projection.project_id,
        entity_type="person",
        canonical_name="Drawn entity",
    )
    session.add(entity)
    session.flush()
    relationship = EntityRelationship(
        tenant_id=projection.tenant_id,
        project_id=projection.project_id,
        from_entity_id=entity.id,
        to_entity_id=entity.id,
        relationship_type="test_edge",
        properties={},
    )
    session.add(relationship)
    session.flush()
    session.add(
        NetworkGraphProjectionNode(
            tenant_id=projection.tenant_id,
            projection_id=projection.id,
            entity_id=entity.id,
            x=0,
            y=0,
            lod_rank=0,
        )
    )
    session.add(
        NetworkGraphProjectionEdge(
            tenant_id=projection.tenant_id,
            projection_id=projection.id,
            relationship_id=relationship.id,
            from_entity_id=entity.id,
            to_entity_id=entity.id,
            relationship_type="test_edge",
            lod_rank=0,
        )
    )


def _node_count(session: Session, projection: NetworkGraphProjection) -> int:
    return len(
        session.exec(
            select(NetworkGraphProjectionNode).where(
                col(NetworkGraphProjectionNode.projection_id) == projection.id
            )
        ).all()
    )


def _edge_count(session: Session, projection: NetworkGraphProjection) -> int:
    return len(
        session.exec(
            select(NetworkGraphProjectionEdge).where(
                col(NetworkGraphProjectionEdge.projection_id) == projection.id
            )
        ).all()
    )
