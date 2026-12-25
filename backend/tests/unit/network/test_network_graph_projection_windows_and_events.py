"""Network graph projection tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

import numpy as np

from backend.core.network.projections.layout.multilevel.components import layout_graph_positions
from backend.modules.ontology.property_filters import parse_property_filters
from backend.tests.unit.network.network_graph_projection_helpers import *  # noqa: F403


def test_projection_layout_is_stable_and_places_every_node() -> None:
    links = np.array(
        [[0, 1], [0, 2], [0, 3], [3, 4]],
        dtype=np.int32,
    )

    first = layout_graph_positions(5, links)
    second = layout_graph_positions(5, links)

    assert np.array_equal(first, second)
    assert np.all(np.isfinite(first))
    assert len({tuple(row) for row in first}) == 5


def test_projection_layout_keeps_linked_clusters_closer_than_unlinked_ones() -> None:
    """Cross-cluster edges have to pull; an unlinked cluster has to drift off."""

    links = np.array(
        [[0, 1], [2, 3], [4, 5], [0, 2], [1, 3]],
        dtype=np.int32,
    )

    coordinates = layout_graph_positions(6, links)

    def centroid(indices: list[int]) -> tuple[float, float]:
        block = coordinates[indices]
        return float(block[:, 0].mean()), float(block[:, 1].mean())

    ab_distance = math.dist(centroid([0, 1]), centroid([2, 3]))
    ac_distance = math.dist(centroid([0, 1]), centroid([4, 5]))
    assert ab_distance < ac_distance


def test_projected_window_matches_graph_response_shape(
    db_session: Session,
    project: Project,
) -> None:
    ada, _lab, rel = _seed_graph(db_session, project)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    window = load_projected_graph_window(
        db_session,
        projection=projection,
        max_nodes=2,
        max_edges=100,
    )

    assert len(window.nodes) == 2
    assert window.mode == "ranked"
    assert window.has_more_nodes is False
    assert window.has_more_edges is False
    assert all(math.isfinite(node["x"]) and math.isfinite(node["y"]) for node in window.nodes)
    assert {node["entity_type"] for node in window.nodes} == {"person", "organization"}
    assert window.type_counts == {"person": 1, "organization": 1}
    assert window.edges[0]["id"] == str(rel.id)
    assert window.edges[0]["source"] == str(ada.id)
    assert window.edges[0]["lod_rank"] == 0


def test_projected_ranked_window_prefers_edge_endpoints_over_isolated_ranked_nodes(
    db_session: Session,
    project: Project,
) -> None:
    isolated_a = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="High ranked isolated author",
        mention_count=100,
    )
    isolated_b = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="High ranked isolated publication",
        mention_count=100,
    )
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="coauthorship_edge",
        canonical_name="Coauthorship event",
        mention_count=1,
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Connected author",
        mention_count=1,
    )
    db_session.add_all([isolated_a, isolated_b, source, target])
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="coauthorship_source_author",
        properties={},
    )
    db_session.add(relationship)
    db_session.flush()

    projection = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        graph_signature="manual-test",
        layout_algorithm=NETWORK_GRAPH_LAYOUT_ALGORITHM,
        node_count=4,
        edge_count=1,
        community_count=1,
    )
    db_session.add(projection)
    db_session.flush()
    for entity, rank in (
        (isolated_a, 0),
        (isolated_b, 1),
        (source, 10),
        (target, 11),
    ):
        db_session.add(
            NetworkGraphProjectionNode(
                tenant_id=project.tenant_id,
                projection_id=projection.id,
                entity_id=entity.id,
                x=float(rank),
                y=float(rank),
                degree=1 if entity.id in {source.id, target.id} else 0,
                pagerank=1.0 / (rank + 1),
                betweenness=0.0,
                community=0,
                lod_rank=rank,
            )
        )
    db_session.add(
        NetworkGraphProjectionEdge(
            tenant_id=project.tenant_id,
            projection_id=projection.id,
            relationship_id=relationship.id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type=relationship.relationship_type,
            lod_rank=0,
            source_community=0,
            target_community=0,
            intra_community=True,
        )
    )
    db_session.commit()

    window = load_projected_graph_window(
        db_session,
        projection=projection,
        max_nodes=2,
        max_edges=10,
    )

    assert {node["id"] for node in window.nodes} == {str(source.id), str(target.id)}
    assert len(window.edges) == 1
    assert window.edges[0]["source"] == str(source.id)
    assert window.edges[0]["target"] == str(target.id)
    assert window.has_more_nodes is True


def test_projected_ranked_window_applies_entity_type_filter(
    db_session: Session,
    project: Project,
) -> None:
    _ada, lab, _rel = _seed_graph(db_session, project)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    window = load_projected_graph_window(
        db_session,
        projection=projection,
        max_nodes=10,
        max_edges=100,
        entity_types=["organization"],
    )

    assert [node["id"] for node in window.nodes] == [str(lab.id)]
    assert {node["entity_type"] for node in window.nodes} == {"organization"}
    assert window.edges == []


def test_projected_focus_window_caps_nodes_and_edges(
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
        for index in range(5)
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

    window = load_projected_graph_window(
        db_session,
        projection=projection,
        max_nodes=3,
        max_edges=1,
        center_entity_ids=[center.id],
        hops=1,
    )

    assert window.mode == "focus"
    assert window.center_entity_ids[0] == center.id
    assert window.hops == 1
    assert window.has_more_nodes is True
    assert window.has_more_edges is True
    assert len(window.nodes) == 3
    assert len(window.edges) == 1
    assert window.nodes[0]["id"] == str(center.id)
    assert all(math.isfinite(node["x"]) and math.isfinite(node["y"]) for node in window.nodes)
    selected_ids = {node["id"] for node in window.nodes}
    assert all(
        edge["source"] in selected_ids and edge["target"] in selected_ids for edge in window.edges
    )


def test_asset_compute_ignores_trigger_metadata_for_project_scoped_projection(
    db_session: Session,
    project: Project,
    monkeypatch,
    tmp_path,
) -> None:
    from backend.core.network.projections.binary import cache
    from backend.modules.object_storage.local import LocalFilesystemBackend

    storage = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr(cache, "get_object_storage", lambda: storage)
    _seed_graph(db_session, project)
    mapping_id = uuid.uuid4()
    materialization_id = uuid.uuid4()
    db_session.add(
        AssetMaterialization(
            id=materialization_id,
            tenant_id=project.tenant_id,
            asset_kind=AssetKind.TABULAR_ONTOLOGY_MAPPING.value,
            asset_id=mapping_id,
            emitted_at=datetime.now(timezone.utc),
            metadata_json={},
        )
    )
    projection_run = OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=project.id,
        source_materialization_id=materialization_id,
        trigger_kind="test",
        projector_id="network_graph_projection_test",
        write_scope=f"network:{project.id}",
    )
    db_session.add(projection_run)
    db_session.commit()

    result = materialize_network_graph_projection_asset(
        context=_context(
            db_session,
            project=project,
            metadata={
                "mapping_id": str(mapping_id),
                "ontology_projection_run_id": str(projection_run.id),
                "materialization_id": str(materialization_id),
            },
        )
    )
    db_session.commit()

    projection = db_session.get(NetworkGraphProjection, uuid.UUID(result["projection_id"]))
    assert projection is not None
    assert (projection.metadata_json or {}).get("source_mapping_id") is None
    assert (projection.metadata_json or {}).get("source_projection_run_id") is None
    assert (projection.metadata_json or {}).get("source_materialization_id") is None
    assert result["graph_signature"] == projection.graph_signature


def test_tabular_ontology_event_requests_project_projection(
    db_session: Session,
    project: Project,
) -> None:
    from backend.modules.asset_graph.sensors.concrete.network_graph_projection import (
        network_graph_projection_on_tabular_ontology_materialized,
    )

    mapping_id = uuid.uuid4()
    event = DomainEvent(
        verb="ontology.tabular.materialized",
        asset_kind=AssetKind.DATATABLE.value,
        asset_id=uuid.uuid4(),
        project_id=project.id,
        payload={
            "mapping_id": str(mapping_id),
            "ontology_projection_run_id": str(uuid.uuid4()),
            "materialization_id": str(uuid.uuid4()),
        },
    )

    requests = network_graph_projection_on_tabular_ontology_materialized(
        event=event,
        session=db_session,
    )

    assert len(requests) == 1
    assert requests[0].asset_key == NETWORK_GRAPH_PROJECTION_ASSET_KEY
    assert requests[0].partition_key == str(project.id)
    assert requests[0].include_upstream is False
    assert requests[0].metadata == {}
    assert has_partition_key(
        db_session,
        NETWORK_GRAPH_PROJECTION_PARTITION_SPEC,
        str(project.id),
    )


def test_property_filter_keeps_edges_and_their_counterpart_nodes(
    db_session: Session,
    project: Project,
) -> None:
    """A property only one side of an edge carries must not empty the graph.

    Prod symptom: filtering coaches by ``sport_code`` (a person-only
    property) returned 0 nodes and 0 edges, because institutions failed the
    filter and edges required BOTH endpoints to match. An operator filtering
    for basketball coaches expects to see those coaches AND the schools
    their edges land on.
    """
    from backend.models.knowledge.ontology_property_definitions import (
        OntologyPropertyDefinition,
    )
    from backend.models.knowledge.ontology_property_values import OntologyPropertyValue

    ada, lab, _rel = _seed_graph(db_session, project)
    ada.properties = {"sport_code": "Men's Basketball"}
    db_session.add(ada)
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="sport_code",
            value_type="string",
        )
    )
    db_session.add(
        OntologyPropertyValue(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=ada.id,
            target_kind="entity",
            property_name="sport_code",
            value_type="string",
            raw_text="Men's Basketball",
            value_text="Men's Basketball",
        )
    )
    db_session.commit()

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    window = load_projected_graph_window(
        db_session,
        projection=projection,
        max_nodes=10,
        max_edges=100,
        property_filters=parse_property_filters(["sport_code:eq:Men's Basketball"]),
    )

    node_ids = {node["id"] for node in window.nodes}
    assert str(ada.id) in node_ids, "the matching entity must be present"
    assert str(lab.id) in node_ids, "its edge counterpart must come back as context"
    assert len(window.edges) == 1, "the edge between them must survive the filter"


def test_property_filter_with_no_matches_still_returns_nothing(
    db_session: Session,
    project: Project,
) -> None:
    """Context expansion must not resurrect a genuinely empty result."""
    _ada, _lab, _rel = _seed_graph(db_session, project)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    window = load_projected_graph_window(
        db_session,
        projection=projection,
        max_nodes=10,
        max_edges=100,
        property_filters=parse_property_filters(["sport_code:eq:Nothing Matches"]),
    )
    assert window.nodes == []
    assert window.edges == []
