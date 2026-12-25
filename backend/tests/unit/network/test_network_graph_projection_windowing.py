"""Tests for projection-backed network window ranking."""

from __future__ import annotations

from sqlmodel import Session, col, select

from backend.core.network.projections import (
    NETWORK_GRAPH_LAYOUT_ALGORITHM,
    load_projected_graph_window,
    materialize_network_graph_projection,
)
from backend.core.network.projections.windows.ranking import projected_spatial_node_rows
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)


def test_materialization_retains_all_high_degree_hub_edges_with_bounded_ranks(
    db_session: Session,
    project: Project,
) -> None:
    publications = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="publication",
            canonical_name=f"Publication {index}",
            mention_count=100 - index,
        )
        for index in range(2)
    ]
    db_session.add_all(publications)
    db_session.flush()

    for pub_index, publication in enumerate(publications):
        for event_index in range(4):
            event = Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="coauthorship_edge",
                canonical_name=f"Publication {pub_index} event {event_index}",
                mention_count=1,
            )
            db_session.add(event)
            db_session.flush()
            db_session.add(
                EntityRelationship(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    from_entity_id=event.id,
                    to_entity_id=publication.id,
                    relationship_type="coauthorship_publication",
                    properties={},
                )
            )
    db_session.commit()

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    edge_rows = db_session.exec(
        select(NetworkGraphProjectionEdge)
        .where(col(NetworkGraphProjectionEdge.projection_id) == projection.id)
        .order_by(col(NetworkGraphProjectionEdge.lod_rank).asc())
    ).all()

    assert len(edge_rows) == 8
    assert {row.to_entity_id for row in edge_rows} == {
        publication.id for publication in publications
    }
    assert all(0 <= row.lod_rank < 1_000_000_000 for row in edge_rows)


def test_projected_ranked_window_reserves_room_for_top_ranked_nodes(
    db_session: Session,
    project: Project,
) -> None:
    ranked_entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="publication",
            canonical_name=f"Ranked publication {index}",
            mention_count=100 - index,
        )
        for index in range(4)
    ]
    hub = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Connected publication",
        mention_count=1,
    )
    event_nodes = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="coauthorship_edge",
            canonical_name=f"Coauthorship event {index}",
            mention_count=1,
        )
        for index in range(4)
    ]
    db_session.add_all([*ranked_entities, hub, *event_nodes])
    db_session.flush()

    relationships = []
    for event in event_nodes:
        relationship = EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=event.id,
            to_entity_id=hub.id,
            relationship_type="coauthorship_publication",
            properties={},
        )
        relationships.append(relationship)
        db_session.add(relationship)
    db_session.flush()

    projection = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        graph_signature="manual-window-budget-test",
        layout_algorithm=NETWORK_GRAPH_LAYOUT_ALGORITHM,
        node_count=9,
        edge_count=len(relationships),
        community_count=1,
    )
    db_session.add(projection)
    db_session.flush()

    ranked_rows = [*ranked_entities, hub, *event_nodes]
    for rank, entity in enumerate(ranked_rows):
        db_session.add(
            NetworkGraphProjectionNode(
                tenant_id=project.tenant_id,
                projection_id=projection.id,
                entity_id=entity.id,
                x=float(rank),
                y=float(rank),
                degree=1 if entity.id == hub.id or entity in event_nodes else 0,
                pagerank=1.0 / (rank + 1),
                betweenness=0.0,
                community=0,
                lod_rank=rank,
            )
        )
    for rank, relationship in enumerate(relationships):
        db_session.add(
            NetworkGraphProjectionEdge(
                tenant_id=project.tenant_id,
                projection_id=projection.id,
                relationship_id=relationship.id,
                from_entity_id=relationship.from_entity_id,
                to_entity_id=relationship.to_entity_id,
                relationship_type=relationship.relationship_type,
                lod_rank=rank,
                source_community=0,
                target_community=0,
                intra_community=True,
            )
        )
    db_session.commit()

    window = load_projected_graph_window(
        db_session,
        projection=projection,
        max_nodes=6,
        max_edges=10,
    )

    returned_ids = {node["id"] for node in window.nodes}
    assert len(window.nodes) == 6
    assert sum(node["entity_type"] == "coauthorship_edge" for node in window.nodes) == 3
    assert str(ranked_entities[0].id) in returned_ids
    assert str(ranked_entities[1].id) in returned_ids
    assert len(window.edges) == 3
    assert window.has_more_nodes is True


def _add_projection_node(
    db_session: Session,
    *,
    project: Project,
    projection: NetworkGraphProjection,
    x: float,
    y: float,
    lod_rank: int,
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name=f"Node {lod_rank}",
        mention_count=1,
    )
    db_session.add(entity)
    db_session.flush()
    db_session.add(
        NetworkGraphProjectionNode(
            tenant_id=project.tenant_id,
            projection_id=projection.id,
            entity_id=entity.id,
            x=x,
            y=y,
            degree=0,
            pagerank=0.0,
            betweenness=0.0,
            community=0,
            lod_rank=lod_rank,
        )
    )
    return entity


def test_spatial_window_returns_top_ranked_nodes_inside_bbox(
    db_session: Session,
    project: Project,
) -> None:
    projection = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        graph_signature="manual-spatial-window-test",
        layout_algorithm=NETWORK_GRAPH_LAYOUT_ALGORITHM,
        node_count=6,
        edge_count=0,
        community_count=1,
    )
    db_session.add(projection)
    db_session.flush()

    # Four nodes inside the box (0,0)..(10,10), importance by lod_rank, plus
    # one on the boundary and two far outside.
    inside = {
        lod_rank: _add_projection_node(
            db_session,
            project=project,
            projection=projection,
            x=x,
            y=y,
            lod_rank=lod_rank,
        )
        for lod_rank, (x, y) in {
            0: (4.0, 4.0),
            1: (2.0, 2.0),
            2: (3.0, 3.0),
            3: (10.0, 10.0),  # exactly on the boundary -> inclusive
        }.items()
    }
    for lod_rank, (x, y) in {4: (100.0, 100.0), 5: (-100.0, -50.0)}.items():
        _add_projection_node(
            db_session,
            project=project,
            projection=projection,
            x=x,
            y=y,
            lod_rank=lod_rank,
        )
    db_session.commit()

    rows = projected_spatial_node_rows(
        db_session,
        projection=projection,
        bbox=(0.0, 0.0, 10.0, 10.0),
        max_nodes=3,
    )

    # Top 3 by lod_rank within the box; the 4th in-box node (rank 3) and both
    # out-of-box nodes are excluded.
    assert [row.lod_rank for row in rows] == [0, 1, 2]
    assert {row.entity_id for row in rows} == {
        inside[0].id,
        inside[1].id,
        inside[2].id,
    }

    # The full window path tags the mode and keeps streaming (graph > window).
    window = load_projected_graph_window(
        db_session,
        projection=projection,
        max_nodes=3,
        max_edges=10,
        bbox=(0.0, 0.0, 10.0, 10.0),
    )
    assert window.mode == "spatial"
    assert window.has_more_nodes is True
    assert len(window.nodes) == 3
