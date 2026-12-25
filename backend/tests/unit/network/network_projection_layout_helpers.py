"""Shared database fixtures for the network graph projection layout tests.

One chain projection inserted set-based, one coordinate read, and one project
materialized through the real path. Three files contract different halves of
the layout stage against the same shapes; duplicating the inserts in each one
is how they drift apart.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

import backend.core.network.projections.materialization as projection_materialization
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection


def chain_projection(
    db_session: Session,
    project: Project,
    *,
    node_count: int,
    signature: str = "multilevel",
) -> NetworkGraphProjection:
    """A projection holding one ``node_count``-long chain, inserted set-based."""

    projection = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        graph_signature=signature,
        layout_algorithm="test-multilevel",
    )
    db_session.add(projection)
    db_session.flush()
    params = {
        "projection_id": projection.id,
        "tenant_id": project.tenant_id,
        "project_id": project.id,
        "node_count": node_count,
    }
    # Projected rows take their access from the graph records they draw.
    db_session.execute(
        text(
            "INSERT INTO entities "
            "(id, tenant_id, project_id, created_at, updated_at, entity_type, canonical_name, "
            "aliases, properties, mention_count) "
            "SELECT md5('entity-' || n)::uuid, :tenant_id, :project_id, now(), now(), 'person', "
            "'Chain ' || n, '{}', '{}', 1 FROM generate_series(1, :node_count) n"
        ),
        params,
    )
    db_session.execute(
        text(
            "INSERT INTO entity_relationships "
            "(id, tenant_id, project_id, created_at, updated_at, from_entity_id, to_entity_id, "
            "relationship_type, properties) "
            "SELECT md5('relationship-' || n)::uuid, :tenant_id, :project_id, now(), now(), "
            "md5('entity-' || n)::uuid, md5('entity-' || (n + 1))::uuid, 'chain', '{}' "
            "FROM generate_series(1, :node_count - 1) n"
        ),
        params,
    )
    db_session.execute(
        text(
            "INSERT INTO network_graph_projection_nodes "
            "(id, tenant_id, created_at, updated_at, projection_id, entity_id, x, y, "
            "degree, pagerank, betweenness, community, lod_rank) "
            "SELECT md5('node-' || n)::uuid, :tenant_id, now(), now(), :projection_id, "
            "md5('entity-' || n)::uuid, 0, 0, 2, 0, 0, 0, n "
            "FROM generate_series(1, :node_count) n"
        ),
        params,
    )
    db_session.execute(
        text(
            "INSERT INTO network_graph_projection_edges "
            "(id, tenant_id, created_at, updated_at, projection_id, relationship_id, "
            "from_entity_id, to_entity_id, relationship_type, lod_rank, source_community, "
            "target_community, intra_community, evidence_class) "
            "SELECT md5('edge-' || n)::uuid, :tenant_id, now(), now(), :projection_id, "
            "md5('relationship-' || n)::uuid, md5('entity-' || n)::uuid, "
            "md5('entity-' || (n + 1))::uuid, 'chain', n, 0, 0, true, 1 "
            "FROM generate_series(1, :node_count - 1) n"
        ),
        params,
    )
    return projection


def coordinates(db_session: Session, projection_id: uuid.UUID) -> dict[uuid.UUID, tuple]:
    return {
        row.entity_id: (row.x, row.y)
        for row in db_session.execute(
            text(
                "SELECT entity_id, x, y FROM network_graph_projection_nodes "
                "WHERE projection_id = :projection_id"
            ),
            {"projection_id": projection_id},
        ).all()
    }


def seed_layout_project(
    db_session: Session,
    project: Project,
) -> tuple[list[Entity], Any]:
    """Materialize a four-node chain through the real materialization path."""

    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=f"Person {index}",
            mention_count=index + 1,
        )
        for index in range(4)
    ]
    db_session.add_all(entities)
    db_session.flush()
    db_session.add_all(
        [
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=entities[index].id,
                to_entity_id=entities[index + 1].id,
                relationship_type="knows",
                properties={},
            )
            for index in (0, 1, 2)
        ]
    )
    db_session.commit()
    projection = projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    return entities, projection
