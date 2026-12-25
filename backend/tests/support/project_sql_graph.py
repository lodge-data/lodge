"""A fresh two-node graph built under its actual project reader."""

import uuid

from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections import network_graph_signature
from backend.core.network.projections.contracts import NETWORK_GRAPH_LAYOUT_ALGORITHM
from backend.core.network.projections.inputs_watermark import (
    INPUTS_AS_OF_KEY,
    read_inputs_watermark,
)
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)


def graph_fixture(session: Session, project: Project) -> NetworkGraphProjection:
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        return _build(session, project)


def _build(session: Session, project: Project) -> NetworkGraphProjection:
    source = Entity(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="Drug",
        canonical_name="Semaglutide",
        mention_count=10,
    )
    target = Entity(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="Outcome",
        canonical_name="Obesity Recidivism",
        mention_count=7,
    )
    rel = EntityRelationship(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="TREATS",
        confidence=0.9,
        review_status="accepted",
    )
    session.add(source)
    session.add(target)
    session.add(rel)
    session.commit()

    projection = NetworkGraphProjection(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        graph_signature=network_graph_signature(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        ),
        # Must be the real layout constant: the projection freshness gate rejects
        # any other value, so a placeholder here leaves the projection "stale" and
        # graph SQL unreadable (the whole point these tests exercise).
        layout_algorithm=NETWORK_GRAPH_LAYOUT_ALGORITHM,
        metadata_json={INPUTS_AS_OF_KEY: read_inputs_watermark().isoformat()},
        node_count=2,
        edge_count=1,
        community_count=1,
    )
    session.add(projection)
    session.flush()
    session.add(
        NetworkGraphProjectionNode(
            id=uuid.uuid4(),
            projection_id=projection.id,
            tenant_id=project.tenant_id,
            entity_id=source.id,
            x=0,
            y=0,
            degree=1,
            pagerank=0.6,
            betweenness=0,
            community=1,
            lod_rank=1,
        )
    )
    session.add(
        NetworkGraphProjectionNode(
            id=uuid.uuid4(),
            projection_id=projection.id,
            tenant_id=project.tenant_id,
            entity_id=target.id,
            x=1,
            y=1,
            degree=1,
            pagerank=0.4,
            betweenness=0,
            community=1,
            lod_rank=2,
        )
    )
    session.add(
        NetworkGraphProjectionEdge(
            id=uuid.uuid4(),
            projection_id=projection.id,
            tenant_id=project.tenant_id,
            relationship_id=rel.id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type=rel.relationship_type,
            lod_rank=1,
            source_community=1,
            target_community=1,
            intra_community=True,
        )
    )
    session.commit()
    session.refresh(projection)
    return projection
