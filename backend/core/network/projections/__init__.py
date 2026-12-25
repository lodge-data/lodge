"""Public package surface for persisted ontology network graph projections."""

from __future__ import annotations

import backend.core.network.projections.contracts as _contracts
import backend.core.network.projections.signature as _signature
import backend.core.network.projections.windows.loader as _window_loader
from backend.core.network.projections.contracts import (
    NETWORK_GRAPH_LAYOUT_ALGORITHM,
    NETWORK_GRAPH_LOD_MAX_DEGREE,
    NETWORK_GRAPH_PROJECTION_ASSET_KEY,
    NETWORK_GRAPH_PROJECTION_ENTITY_TYPES,
    NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES,
    NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPES,
    NETWORK_GRAPH_PROJECTION_PARTITION_NAME,
    NETWORK_GRAPH_RANKING_CONTRACT,
    ProjectedGraphWindow,
    coerce_optional_uuid,
    projection_cache_supported,
)
from backend.core.network.projections.export import (
    GraphProjectionSnapshot,
    export_graph_projection_snapshot,
)
from backend.core.network.projections.materialization import materialize_network_graph_projection
from backend.core.network.projections.signature import (
    network_graph_signature,
)
from backend.core.network.projections.store import (
    invalidate_network_graph_projection_cache,
    load_network_graph_projection,
    projection_meta,
)
from backend.core.network.projections.windows.loader import (
    center_window_meta,
    load_projected_graph_tile,
    load_projected_graph_window,
    projection_window_meta,
)
from backend.core.network.projections.world_scope import (
    effective_excluded_entity_types,
)

_COMMUNITY_CLUSTER_MIN_RADIUS = _contracts._COMMUNITY_CLUSTER_MIN_RADIUS
_COMMUNITY_CLUSTER_RADIUS_PER_SQRT_NODE = _contracts._COMMUNITY_CLUSTER_RADIUS_PER_SQRT_NODE
_D3_ALPHA_DECAY = _contracts._D3_ALPHA_DECAY
_D3_CHARGE_CHUNK_SIZE = _contracts._D3_CHARGE_CHUNK_SIZE
_D3_FORCE_LAYOUT_SCRIPT = _contracts._D3_FORCE_LAYOUT_SCRIPT
_D3_FORCE_NODE_BINARY_ENV = _contracts._D3_FORCE_NODE_BINARY_ENV
_D3_FORCE_NODE_MODULES_ENV = _contracts._D3_FORCE_NODE_MODULES_ENV
_D3_INITIAL_RADIUS = _contracts._D3_INITIAL_RADIUS
_D3_LINK_DISTANCE = _contracts._D3_LINK_DISTANCE
_D3_MANY_BODY_STRENGTH = _contracts._D3_MANY_BODY_STRENGTH
_D3_MAX_LINK_MULTIPLICITY = _contracts._D3_MAX_LINK_MULTIPLICITY
_D3_VELOCITY_DECAY = _contracts._D3_VELOCITY_DECAY
_GOLDEN_ANGLE = _contracts._GOLDEN_ANGLE
_PYTHON_D3_FORCE_LAYOUT_NODE_LIMIT = _contracts._PYTHON_D3_FORCE_LAYOUT_NODE_LIMIT

_active_graph_revision = _signature._active_graph_revision
_active_graph_revision_token = _signature._active_graph_revision_token
_entity_lookup = _window_loader._entity_lookup
_display_name_lookup = _window_loader._display_name_lookup
_projected_adjacent_edges = _window_loader._projected_adjacent_edges
_projected_edges_between = _window_loader._projected_edges_between
_projected_focus_node_rows = _window_loader._projected_focus_node_rows
_projected_node_rows_by_entity_id = _window_loader._projected_node_rows_by_entity_id

__all__ = [
    "NETWORK_GRAPH_PROJECTION_ASSET_KEY",
    "NETWORK_GRAPH_PROJECTION_PARTITION_NAME",
    "NETWORK_GRAPH_LAYOUT_ALGORITHM",
    "NETWORK_GRAPH_LOD_MAX_DEGREE",
    "NETWORK_GRAPH_RANKING_CONTRACT",
    "NETWORK_GRAPH_PROJECTION_ENTITY_TYPES",
    "NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPES",
    "NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES",
    "ProjectedGraphWindow",
    "coerce_optional_uuid",
    "effective_excluded_entity_types",
    "projection_cache_supported",
    "network_graph_signature",
    "load_network_graph_projection",
    "invalidate_network_graph_projection_cache",
    "projection_meta",
    "materialize_network_graph_projection",
    "GraphProjectionSnapshot",
    "export_graph_projection_snapshot",
    "load_projected_graph_tile",
    "center_window_meta",
    "load_projected_graph_window",
    "projection_window_meta",
]
