"""Network projection audit integrity regressions."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.modules.ontology.e2e_path_audit.projection.network import (
    network_projection_edge_integrity_payload,
)


def test_network_projection_edge_integrity_does_not_trust_node_coverage_counts(
    db_session: Session,
) -> None:
    project_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    with Session(
        bind=db_session.connection(), join_transaction_mode="create_savepoint"
    ) as setup_session:
        project = _project(setup_session, project_id=project_id, owner_id=owner_id)
        source = _entity(setup_session, project, entity_type="author", name="Source")
        target = _entity(setup_session, project, entity_type="publication", name="Target")
        deleted = _entity(setup_session, project, entity_type="publication", name="Deleted")
        relationship = EntityRelationship(
            project_id=project.id,
            from_entity_id=source.id,
            to_entity_id=deleted.id,
            relationship_type="test_edge",
        )
        setup_session.add(relationship)
        setup_session.flush()
        projection = NetworkGraphProjection(
            id=uuid.uuid4(),
            project_id=project.id,
            graph_signature="test",
            layout_algorithm="test",
            node_count=2,
            edge_count=1,
        )
        projection_id = projection.id
        setup_session.add(projection)
        setup_session.flush()
        for index, entity in enumerate((source, target)):
            setup_session.add(
                NetworkGraphProjectionNode(
                    id=uuid.uuid4(),
                    projection_id=projection.id,
                    entity_id=entity.id,
                    x=float(index),
                    y=0,
                    lod_rank=index,
                )
            )
        setup_session.add(
            NetworkGraphProjectionEdge(
                id=uuid.uuid4(),
                projection_id=projection.id,
                relationship_id=relationship.id,
                from_entity_id=source.id,
                to_entity_id=deleted.id,
                relationship_type="test_edge",
                lod_rank=0,
            )
        )
        setup_session.flush()
        # An edge is only written for a real relationship; both go away later.
        setup_session.delete(relationship)
        setup_session.flush()
        setup_session.delete(deleted)
        setup_session.commit()

    node_coverage = {
        "totals": {
            "projected_nodes": 2,
            "projected_excluded_nodes": 0,
        }
    }
    with Session(
        bind=db_session.connection(), join_transaction_mode="create_savepoint"
    ) as audit_session:
        project = audit_session.get(Project, project_id)
        assert project is not None
        payload = network_projection_edge_integrity_payload(
            audit_session,
            project,
            projection_id=projection_id,
            node_coverage=node_coverage,
            projection_node_count=2,
            projection_edge_count=1,
        )

    assert payload["projected_edges"] == 1
    assert payload["missing_target_node_edges"] == 1
    assert payload["missing_endpoint_edges"] == 1


def _project(session: Session, *, project_id: uuid.UUID, owner_id: uuid.UUID) -> Project:
    user = User(
        id=owner_id,
        email=f"network-projection-integrity-{owner_id}@example.test",
        display_name="Network Projection Integrity",
        is_admin=True,
    )
    project = Project(
        id=project_id,
        name="Network projection integrity",
        owner_id=user.id,
    )
    session.add(user)
    session.flush()
    session.add(project)
    session.flush()
    return project


def _entity(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    name: str,
) -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
    )
    session.add(entity)
    session.flush()
    return entity
