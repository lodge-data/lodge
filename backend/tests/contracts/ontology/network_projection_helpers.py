"""Network projection fixtures for ontology contract tests."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.core.network.projections import network_graph_signature
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)


def seed_fresh_network_projection(
    session: Session,
    project: Project,
    *,
    entities: list[Entity],
    relationships: list[EntityRelationship],
) -> NetworkGraphProjection:
    active_revision_id = (
        str(project.active_entity_graph_revision_id)
        if project.active_entity_graph_revision_id is not None
        else None
    )
    projection = NetworkGraphProjection(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        graph_signature="pending",
        layout_algorithm="test",
        node_count=len(entities),
        edge_count=len(relationships),
        metadata_json={
            "active_entity_graph_revision_id": active_revision_id,
            "source_revision_manifest_id": active_revision_id,
        },
    )
    session.add(projection)
    session.flush()
    for index, entity in enumerate(entities):
        session.add(
            NetworkGraphProjectionNode(
                id=uuid.uuid4(),
                tenant_id=project.tenant_id,
                projection_id=projection.id,
                entity_id=entity.id,
                x=float(index),
                y=0.0,
                lod_rank=index,
            )
        )
    for index, relationship in enumerate(relationships):
        session.add(
            NetworkGraphProjectionEdge(
                id=uuid.uuid4(),
                tenant_id=project.tenant_id,
                projection_id=projection.id,
                relationship_id=relationship.id,
                from_entity_id=relationship.from_entity_id,
                to_entity_id=relationship.to_entity_id,
                relationship_type=relationship.relationship_type,
                lod_rank=index,
            )
        )
    session.flush()
    projection.graph_signature = network_graph_signature(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    session.add(projection)
    session.flush()
    return projection
