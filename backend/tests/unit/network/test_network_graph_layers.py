"""Layered graph caches retain canonical edges and never replace the world map."""

from sqlmodel import col, select

from backend.core.network.projections import materialize_network_graph_projection
from backend.core.network.projections.layer_scope import (
    GraphLayer,
    current_graph_layer,
    graph_layer_scope,
    projection_asset_key,
)
from backend.core.network.projections.store import load_network_graph_projection
from backend.models.knowledge.entities import EntityRelationship
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.tests.unit.misc.test_world_view_stratum_filter import _define_type, _entity


def test_scope_restores_after_failure():
    assert current_graph_layer() == GraphLayer.WORLD
    try:
        with graph_layer_scope(GraphLayer.ALL):
            assert projection_asset_key() == "network_graph_projection_all"
            raise RuntimeError("cancelled")
    except RuntimeError:
        pass
    assert current_graph_layer() == GraphLayer.WORLD
    assert projection_asset_key() == "network_graph_projection"


def test_layer_projections_keep_cross_layer_relationships_and_isolate_caches(db_session, project):
    _define_type(db_session, project, "machine", "world")
    _define_type(db_session, project, "job", "operational")
    machine = _entity(db_session, project, "machine", "Press")
    job = _entity(db_session, project, "job", "Make brackets")
    unknown = _entity(db_session, project, "legacy_part", "Bracket")
    db_session.flush()
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=job.id,
            to_entity_id=machine.id,
            relationship_type="uses",
            properties={},
        )
    )
    db_session.commit()
    expected = {
        GraphLayer.WORLD: ({machine.id, unknown.id}, 0),
        GraphLayer.OPERATIONAL: ({job.id}, 0),
        GraphLayer.ALL: ({machine.id, job.id, unknown.id}, 1),
    }
    ids = {}
    for layer, (nodes, edge_count) in expected.items():
        with graph_layer_scope(layer):
            projection = materialize_network_graph_projection(
                db_session, project_id=project.id, tenant_id=project.tenant_id
            )
            db_session.commit()
            ids[layer] = projection.id
            actual = set(
                db_session.exec(
                    select(NetworkGraphProjectionNode.entity_id).where(
                        col(NetworkGraphProjectionNode.projection_id) == projection.id
                    )
                ).all()
            )
            assert actual == nodes
            edges = db_session.exec(
                select(NetworkGraphProjectionEdge).where(
                    col(NetworkGraphProjectionEdge.projection_id) == projection.id
                )
            ).all()
            assert len(edges) == edge_count
            if edges:
                assert edges[0].from_entity_id == job.id
                assert edges[0].to_entity_id == machine.id
    assert len(set(ids.values())) == 3
    for layer in expected:
        with graph_layer_scope(layer):
            assert (
                load_network_graph_projection(
                    db_session, project_id=project.id, tenant_id=project.tenant_id
                ).id
                == ids[layer]
            )
            # A second build updates this layer, preserving the other two.
            assert (
                materialize_network_graph_projection(
                    db_session, project_id=project.id, tenant_id=project.tenant_id
                ).id
                == ids[layer]
            )


def test_change_refreshes_cached_layers_only_in_event_scope(db_session, project):
    from backend.models.events.domain_events import DomainEvent
    from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
    from backend.modules.asset_graph.sensors.concrete.network_graph_projection import (
        network_graph_projection_on_ontology_graph_change,
    )

    for layer in (GraphLayer.ALL, GraphLayer.OPERATIONAL):
        db_session.add(
            NetworkGraphProjection(
                project_id=project.id,
                tenant_id=project.tenant_id,
                graph_signature="cached",
                metadata_json={"layer": layer.value},
                layout_algorithm="test",
            )
        )
    db_session.flush()
    event = DomainEvent(
        project_id=project.id,
        tenant_id=project.tenant_id,
        verb="ontology.tabular.materialized",
        payload={},
    )
    requests = network_graph_projection_on_ontology_graph_change(event=event, session=db_session)
    assert {request.asset_key for request in requests} == {
        projection_asset_key(layer) for layer in GraphLayer
    }
    event.tenant_id = None
    requests = network_graph_projection_on_ontology_graph_change(event=event, session=db_session)
    assert [request.asset_key for request in requests] == [projection_asset_key(GraphLayer.WORLD)]
