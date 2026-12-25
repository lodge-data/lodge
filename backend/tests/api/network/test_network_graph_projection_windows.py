"""API coverage for cached network graph projection windows."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections import materialize_network_graph_projection
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.modules.ontology.entity_profiles.service import materialize_entity_profile

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_network_graph_uses_fresh_projection(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada",
        mention_count=3,
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Lovelace Lab",
        mention_count=2,
    )
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="works_at",
        properties={"role": "researcher"},
    )
    db_session.add(source)
    db_session.add(target)
    db_session.add(relationship)
    db_session.commit()

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    response = admin_client.get(f"/api/network/graph?project_id={project.id}")
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["meta"]["graph_projection"]["status"] == "fresh"
    assert body["meta"]["graph_projection"]["id"] == str(projection.id)
    assert body["meta"]["graph_window"]["mode"] == "ranked"
    assert body["meta"]["graph_window"]["max_nodes"] == 500
    assert body["meta"]["graph_window"]["has_more_nodes"] is False
    assert {node["id"] for node in body["nodes"]} == {str(source.id), str(target.id)}
    for node in body["nodes"]:
        assert isinstance(node["x"], float)
        assert isinstance(node["y"], float)
        assert isinstance(node["lod_rank"], int)
    assert body["edges"][0]["id"] == str(relationship.id)
    assert body["edges"][0]["lod_rank"] == 0


def test_network_graph_tile_uses_projection_rows(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada",
        mention_count=3,
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Lovelace Lab",
        mention_count=2,
    )
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="works_at",
        properties={"role": "researcher"},
    )
    far_source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="team",
        canonical_name="Far Source",
        mention_count=10,
    )
    far_target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="team",
        canonical_name="Far Target",
        mention_count=10,
    )
    far_relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=far_source.id,
        to_entity_id=far_target.id,
        relationship_type="mentions",
        properties={},
    )
    db_session.add(source)
    db_session.add(target)
    db_session.add(relationship)
    db_session.add(far_source)
    db_session.add(far_target)
    db_session.add(far_relationship)
    db_session.commit()

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    node_positions = {
        source.id: (0.0, 0.0),
        target.id: (10.0, 0.0),
        far_source.id: (-90_000.0, 0.0),
        far_target.id: (90_000.0, 0.0),
    }
    for entity_id, (x, y) in node_positions.items():
        node = db_session.exec(
            select(NetworkGraphProjectionNode)
            .where(NetworkGraphProjectionNode.projection_id == projection.id)
            .where(NetworkGraphProjectionNode.entity_id == entity_id)
        ).one()
        node.x = x
        node.y = y
    local_edge = db_session.exec(
        select(NetworkGraphProjectionEdge)
        .where(NetworkGraphProjectionEdge.projection_id == projection.id)
        .where(NetworkGraphProjectionEdge.relationship_id == relationship.id)
    ).one()
    far_edge = db_session.exec(
        select(NetworkGraphProjectionEdge)
        .where(NetworkGraphProjectionEdge.projection_id == projection.id)
        .where(NetworkGraphProjectionEdge.relationship_id == far_relationship.id)
    ).one()
    local_edge.lod_rank = 100
    far_edge.lod_rank = 0
    db_session.commit()

    response = admin_client.get(
        "/api/network/graph"
        f"?project_id={project.id}"
        "&tile=true&compact=true&max_nodes=10&max_edges=1"
        "&min_x=-100000&min_y=-100000&max_x=100000&max_y=100000"
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["meta"]["graph_window"]["mode"] == "spatial"
    assert {node[0] for node in body["nodes"]} == {str(source.id), str(target.id)}
    edge = body["edges"][0]
    assert edge[:5] == [
        str(relationship.id),
        str(source.id),
        str(target.id),
        "works_at",
        0,
    ]
    assert edge[7] is False


def test_network_stats_uses_fresh_projection_without_live_graph(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada",
        mention_count=3,
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Lovelace Lab",
        mention_count=2,
    )
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="works_at",
        properties={"role": "researcher"},
    )
    db_session.add(source)
    db_session.add(target)
    db_session.add(relationship)
    db_session.commit()

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    def fail_live_graph(*_args, **_kwargs):
        raise AssertionError("network stats should use the projection cache")

    monkeypatch.setattr("backend.api.network.build_project_graph", fail_live_graph)

    response = admin_client.get(f"/api/network/stats?project_id={project.id}")
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["node_count"] == projection.node_count
    assert body["edge_count"] == projection.edge_count
    assert body["density"] == 0.5
    assert body["avg_degree"] == 1.0
    assert body["type_counts"] == {"organization": 1, "person": 1}
    assert body["relationship_type_counts"] == {"works_at": 1}
    assert body["graph_projection"]["status"] == "fresh"
    assert body["graph_projection"]["id"] == str(projection.id)
    assert body["stats_source"] == "network_graph_projection"


def test_network_entity_detail_uses_projection_metrics_without_live_graph(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada",
        mention_count=3,
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Lovelace Lab",
        mention_count=2,
    )
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="works_at",
        properties={"role": "researcher"},
    )
    db_session.add(source)
    db_session.add(target)
    db_session.add(relationship)
    db_session.commit()

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    def fail_live_graph(*_args, **_kwargs):
        raise AssertionError("entity detail should use projection metrics")

    monkeypatch.setattr("backend.api.network.build_project_graph", fail_live_graph)

    response = admin_client.get(f"/api/network/entity/{source.id}?project_id={project.id}")
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["graph_projection"]["status"] == "fresh"
    assert body["graph_projection"]["id"] == str(projection.id)
    assert body["metrics"]["status"] == "fresh"
    assert body["metrics"]["source"] == "network_graph_projection"
    assert body["metrics"]["degree"] == 1
    assert body["metrics"]["out_degree"] == 1
    assert body["metrics"]["in_degree"] == 0
    projected_node = db_session.exec(
        select(NetworkGraphProjectionNode).where(
            NetworkGraphProjectionNode.projection_id == projection.id,
            NetworkGraphProjectionNode.entity_id == source.id,
        )
    ).one()
    assert body["metrics"]["community"] == projected_node.community


def test_network_entity_detail_prefers_live_properties_over_stale_profile(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="shipment",
        canonical_name="Shipment 1042",
        properties={"planned_route": {"geometry": {"coordinates": [[0, 0], [1, 1]]}}},
    )
    db_session.add(entity)
    db_session.flush()
    materialize_entity_profile(db_session, entity, generate_llm_summary=False)
    entity.properties = {
        "planned_route": {"geometry": {"coordinates": [[0, 0], [0.5, 0.25], [1, 1]]}}
    }
    db_session.add(entity)
    db_session.commit()
    with tenant_scope(project.tenant_id):
        materialize_network_graph_projection(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
    db_session.commit()

    response = admin_client.get(f"/api/network/entity/{entity.id}?project_id={project.id}")

    assert response.status_code == 200, response.text
    assert response.json()["properties"]["planned_route"]["geometry"]["coordinates"] == [
        [0, 0],
        [0.5, 0.25],
        [1, 1],
    ]


def test_shortest_path_uses_fresh_projection(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Source",
        mention_count=3,
    )
    middle = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Middle",
        mention_count=3,
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Target",
        mention_count=3,
    )
    db_session.add_all([source, middle, target])
    db_session.flush()
    first = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=middle.id,
        relationship_type="connected_to",
        properties={},
    )
    second = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=middle.id,
        to_entity_id=target.id,
        relationship_type="connected_to",
        properties={},
    )
    db_session.add(first)
    db_session.add(second)
    db_session.commit()

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    def fail_live_graph(*_args, **_kwargs):
        raise AssertionError("shortest path should use the projection cache")

    monkeypatch.setattr("backend.api.network.build_project_graph", fail_live_graph)

    response = admin_client.get(
        "/api/network/shortest-path",
        params={
            "project_id": str(project.id),
            "from_entity_id": str(source.id),
            "to_entity_id": str(target.id),
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["path"] == [str(source.id), str(middle.id), str(target.id)]
    assert body["length"] == 2
    assert body["graph"]["meta"]["graph_projection"]["id"] == str(projection.id)
    assert body["graph"]["meta"]["graph_window"]["mode"] == "path"
    assert {edge["id"] for edge in body["graph"]["edges"]} == {
        str(first.id),
        str(second.id),
    }


def test_centered_network_graph_uses_fresh_projection_window(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    center = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Hub",
        mention_count=10,
    )
    leaves = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name=f"Leaf {index}",
            mention_count=index + 1,
        )
        for index in range(12)
    ]
    db_session.add(center)
    db_session.add_all(leaves)
    db_session.flush()
    for leaf in leaves:
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=center.id,
                to_entity_id=leaf.id,
                relationship_type="connected_to",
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

    response = admin_client.get(
        "/api/network/graph"
        f"?project_id={project.id}"
        f"&center_entity_id={center.id}"
        "&hops=1&max_nodes=10&max_edges=1"
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["meta"]["graph_projection"]["status"] == "fresh"
    assert body["meta"]["graph_projection"]["id"] == str(projection.id)
    assert body["meta"]["graph_window"] == {
        "mode": "focus",
        "max_nodes": 10,
        "max_edges": 1,
        "has_more_nodes": True,
        "has_more_edges": True,
        "center_entity_id": str(center.id),
        "center_entity_ids": [str(center.id)],
        "hops": 1,
    }
    assert body["meta"]["returned_nodes"] == 10
    assert body["meta"]["returned_edges"] == 1
    assert body["nodes"][0]["id"] == str(center.id)
    assert all("x" in node and "y" in node for node in body["nodes"])
