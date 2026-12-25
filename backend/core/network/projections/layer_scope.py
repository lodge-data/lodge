"""Request and worker scope for independently cached network graph layers."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from enum import StrEnum

from backend.core.network.projections.contracts import NETWORK_GRAPH_PROJECTION_ASSET_KEY


class GraphLayer(StrEnum):
    WORLD = "world"
    OPERATIONAL = "operational"
    ALL = "all"


_layer: ContextVar[GraphLayer] = ContextVar("network_graph_layer", default=GraphLayer.WORLD)


def current_graph_layer() -> GraphLayer:
    return _layer.get()


@contextmanager
def graph_layer_scope(layer: GraphLayer) -> Iterator[None]:
    token = _layer.set(layer)
    try:
        yield
    finally:
        _layer.reset(token)


def projection_asset_key(layer: GraphLayer | None = None) -> str:
    layer = layer or current_graph_layer()
    if layer == GraphLayer.WORLD:
        return NETWORK_GRAPH_PROJECTION_ASSET_KEY
    return f"{NETWORK_GRAPH_PROJECTION_ASSET_KEY}_{layer.value}"
