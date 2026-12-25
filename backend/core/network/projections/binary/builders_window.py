"""The ranked-window builder, and the dispatch that picks a window builder.

The QUERY does not generalize. A relational window is a global top-N by
``lod_rank`` with no spatial predicate; a geographic window is a viewport read
whose identity IS its bounding box, and it selects nodes first and then edges by
INCIDENCE rather than containment. So geography has its own builder and
``build_network_graph_binary_window`` delegates to it, which is what keeps
``space`` a total parameter here instead of a value that raises. Every caller
goes through this dispatch; nothing reaches past it to the geographic builder,
or the two entry points drift into two contracts.

The PACKING does generalize, and ``packing._pack_network_graph_rows`` is the
one copy of it, used by both builders.
"""

from __future__ import annotations

import hashlib
from typing import Any

from sqlmodel import Session

from backend.core.network.projections.binary.build_control import checkpoint
from backend.core.network.projections.binary.builders_geo_window import (
    build_network_graph_binary_geo_window,
)
from backend.core.network.projections.binary.color_property import color_property_for_rows
from backend.core.network.projections.binary.constants import NETWORK_GRAPH_BINARY_FORMAT
from backend.core.network.projections.binary.exclusion import projection_artifact_exclusion
from backend.core.network.projections.binary.keys import _window_artifact_key
from backend.core.network.projections.binary.packing import _pack_network_graph_rows
from backend.core.network.projections.binary.queries import (
    _ranked_projection_nodes_sql,
    _ranked_projection_window_edges_sql,
)
from backend.core.network.projections.binary.space_queries import space_artifact_fields
from backend.core.network.projections.binary.window_filters import GeoWindowFilters
from backend.core.network.projections.windows.space import (
    SPACE_LNGLAT,
    SPACE_PROJECTION,
    Space,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection


def build_network_graph_binary_window(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    max_nodes: int,
    max_edges: int,
    include_labels: bool = False,
    space: Space = SPACE_PROJECTION,
    bbox: tuple[float, float, float, float] | None = None,
    color_property: str | None = None,
    filters: GeoWindowFilters | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Pack a ranked projection window without materializing JSON graph objects.

    ``color_property`` names a declared property to encode over this window's own
    nodes, and ``None`` -- every request that did not ask for one -- packs the
    artifact this builder has always packed, byte for byte. An undeclared or
    unencodable name raises ``ColorPropertyError`` for the route to answer 422
    with; packing an empty column instead would serve a uniformly grey map that
    never says why.
    """

    if space == SPACE_LNGLAT:
        return build_network_graph_binary_geo_window(
            session,
            projection=projection,
            max_nodes=max_nodes,
            max_edges=max_edges,
            include_labels=include_labels,
            bbox=bbox,
            color_property=color_property,
            filters=filters,
        )
    if filters:
        # The relational binary window is the unfiltered browse artifact by
        # contract; filtered relational reads are served by the JSON /graph
        # route. Accepting filters here and packing the global top-N would be
        # a filtered-looking key over unfiltered rows.
        raise ValueError("filters are only supported in the lnglat space")
    if bbox is not None:
        # The relational window has no spatial predicate, so a bounding box
        # would change the artifact's KEY without changing a single row it
        # packs: the caller would get a Seattle-keyed artifact full of the
        # global top-N. Refusing is the only honest answer.
        raise ValueError("a bounding box is only meaningful in the lnglat space")

    # The packed arrays exclude restricted records, so the published totals
    # must count open records the same way: a raw stored total beside an
    # open-only packed count is a subtraction that says exactly how many
    # entities are restricted. Resolution is memoized on the session, so this is free when
    # the ensure_* caller already resolved it.
    exclusion = projection_artifact_exclusion(session, projection=projection)
    gated_total_nodes = max(0, projection.node_count - exclusion.count)
    gated_total_edges = max(0, projection.edge_count - exclusion.edge_count)
    node_rows = list(
        session.execute(
            _ranked_projection_nodes_sql(),
            {
                "projection_id": projection.id,
                "max_nodes": max_nodes,
            },
        ).all()
    )
    checkpoint("nodes_loaded", 0, len(node_rows))
    edge_rows = (
        list(
            session.execute(
                _ranked_projection_window_edges_sql(),
                {
                    "projection_id": projection.id,
                    "selected_node_ids": [row.entity_id for row in node_rows],
                    "max_edges": max_edges + 1,
                },
            ).all()
        )
        if node_rows
        else []
    )
    checkpoint("edges_loaded", 0, len(edge_rows))
    limited_edges = edge_rows[:max_edges]
    data = _pack_network_graph_rows(
        session,
        projection=projection,
        node_rows=node_rows,
        edge_rows=limited_edges,
        include_labels=include_labels,
        color_property=color_property_for_rows(
            session,
            projection=projection,
            key=color_property,
            node_rows=node_rows,
        ),
        total_node_count=gated_total_nodes,
        total_edge_count=gated_total_edges,
        graph_window={
            "mode": "ranked",
            "max_nodes": max_nodes,
            "max_edges": max_edges,
            "has_more_nodes": gated_total_nodes > len(node_rows),
            "has_more_edges": len(edge_rows) > max_edges,
        },
    )
    sha256 = hashlib.sha256(data).hexdigest()
    return data, {
        "format": NETWORK_GRAPH_BINARY_FORMAT,
        "blob_key": _window_artifact_key(
            projection,
            sha256,
            max_nodes=max_nodes,
            max_edges=max_edges,
            include_labels=include_labels,
            space=SPACE_PROJECTION,
            color_property=color_property,
        ),
        "byte_size": len(data),
        "sha256": sha256,
        "projection_id": str(projection.id),
        "node_count": len(node_rows),
        "edge_count": len(limited_edges),
        "include_labels": include_labels,
        "node_id_encoding": "array" if include_labels else "uuid16",
        "graph_signature": projection.graph_signature,
        "layout_algorithm": projection.layout_algorithm,
        "max_nodes": max_nodes,
        "max_edges": max_edges,
        # Only when a property was named; see ``builders_full`` for why the
        # uncoloured entry must stay byte-for-byte what it was.
        **({"color_property_key": color_property} if color_property is not None else {}),
        **space_artifact_fields(projection, space=SPACE_PROJECTION),
    }
