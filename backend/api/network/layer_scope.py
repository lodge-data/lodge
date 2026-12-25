"""Apply a validated graph layer to every projection-backed network route."""

from collections.abc import AsyncIterator

from fastapi import Query

from backend.core.network.projections.layer_scope import GraphLayer, graph_layer_scope


async def network_layer_scope(layer: GraphLayer = Query(GraphLayer.WORLD)) -> AsyncIterator[None]:
    with graph_layer_scope(layer):
        yield
