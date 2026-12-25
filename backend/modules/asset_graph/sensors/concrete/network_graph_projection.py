"""Network graph projection invalidation from ontology and identity changes."""

from __future__ import annotations

import logging

from sqlmodel import Session, col, select

from backend.core.network.projections.layer_scope import GraphLayer, projection_asset_key
from backend.models.events.domain_events import DomainEvent
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.asset_graph.assets.network_graph_projection import (
    NETWORK_GRAPH_PROJECTION_PARTITION_SPEC,
)
from backend.modules.asset_graph.core.downstream_policy import should_dispatch_downstreams
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
from backend.modules.asset_graph.sensors import SensorDispatchRequest, sensor

logger = logging.getLogger(__name__)


@sensor(
    name="network-graph-projection-on-ontology-graph-change",
    triggers=[
        "ontology.tabular.materialized",
        "ontology.entity_graph.revision_activated",
        "entity.resolution.decision.accepted",
        "entity.resolution.decision.rejected",
        "entity.identifier_claim.changed",
        "entity.deleted",
        "entity.archived",
        "entity.restored",
        "ontology.projection_policy.changed",
    ],
    targets=[projection_asset_key(layer) for layer in GraphLayer],
    description=(
        "Recomputes GPU-ready ontology graph coordinates and LOD hints after "
        "ontology entity, relationship, identity, or graph-revision state changes."
    ),
)
def network_graph_projection_on_ontology_graph_change(
    *,
    event: DomainEvent,
    session: Session,
) -> tuple[SensorDispatchRequest, ...]:
    if event.project_id is None:
        logger.warning("network projection trigger event %s has no project_id", event.id)
        return ()
    cached = session.exec(
        select(NetworkGraphProjection.metadata_json).where(
            col(NetworkGraphProjection.project_id) == event.project_id,
            col(NetworkGraphProjection.tenant_id) == event.tenant_id,
            col(NetworkGraphProjection.project_branch_id) == event.project_branch_id,
        )
    ).all()
    layers = {GraphLayer.WORLD}
    for metadata in cached:
        value = (metadata or {}).get("layer", "world")
        if value in {layer.value for layer in GraphLayer}:
            layers.add(GraphLayer(value))
    requests = []
    for layer in GraphLayer:
        asset_key = projection_asset_key(layer)
        if layer not in layers or not should_dispatch_downstreams(
            event, session=session, target_asset_key=asset_key
        ):
            continue
        requests.append(
            SensorDispatchRequest(
                asset_key=asset_key,
                partition_key=str(event.project_id),
                include_upstream=False,
                metadata={},
            )
        )
    if requests:
        add_partition_key(session, NETWORK_GRAPH_PROJECTION_PARTITION_SPEC, str(event.project_id))
    return tuple(requests)


network_graph_projection_on_tabular_ontology_materialized = (
    network_graph_projection_on_ontology_graph_change
)


__all__ = [
    "network_graph_projection_on_ontology_graph_change",
    "network_graph_projection_on_tabular_ontology_materialized",
]
