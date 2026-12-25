"""Load bounded graph windows from persisted projection rows."""

from __future__ import annotations

from backend.core.network.projections.windows.loader_edges import (
    _projected_adjacent_edges,
    _projected_edges_between,
    _projected_node_rows_by_entity_id,
)
from backend.core.network.projections.windows.loader_filters import _entity_property_clauses
from backend.core.network.projections.windows.loader_focus import _projected_focus_node_rows
from backend.core.network.projections.windows.loader_full import _load_full_projected_graph_window
from backend.core.network.projections.windows.loader_geo import (
    GEO_WINDOW_MODE,
    geo_incident_edges_with_context,
    load_geo_projected_graph_tile,
)
from backend.core.network.projections.windows.loader_lookups import (
    _display_name_lookup,
    _entity_lookup,
    _relationship_edge_metadata_lookup,
)
from backend.core.network.projections.windows.loader_queries import (
    _full_projection_edges_sql,
    _full_projection_nodes_sql,
)
from backend.core.network.projections.windows.loader_tile import (
    _load_unfiltered_projected_edge_tile,
    load_projected_graph_tile,
)
from backend.core.network.projections.windows.loader_window import (
    center_window_meta,
    load_projected_graph_window,
    projection_window_meta,
)
from backend.core.network.projections.windows.space import (
    SPACE_LNGLAT,
    SPACE_PROJECTION,
    Space,
    coerce_space,
    geo_bbox_token,
    geo_bbox_wraps,
    normalize_longitude,
    quantize_geo_bbox,
)

__all__ = [
    "GEO_WINDOW_MODE",
    "SPACE_LNGLAT",
    "SPACE_PROJECTION",
    "Space",
    "_display_name_lookup",
    "_entity_lookup",
    "_entity_property_clauses",
    "_full_projection_edges_sql",
    "_full_projection_nodes_sql",
    "_load_full_projected_graph_window",
    "_load_unfiltered_projected_edge_tile",
    "_projected_adjacent_edges",
    "_projected_edges_between",
    "_projected_focus_node_rows",
    "_projected_node_rows_by_entity_id",
    "_relationship_edge_metadata_lookup",
    "coerce_space",
    "geo_bbox_token",
    "geo_bbox_wraps",
    "geo_incident_edges_with_context",
    "load_geo_projected_graph_tile",
    "load_projected_graph_tile",
    "load_projected_graph_window",
    "normalize_longitude",
    "center_window_meta",
    "projection_window_meta",
    "quantize_geo_bbox",
]
