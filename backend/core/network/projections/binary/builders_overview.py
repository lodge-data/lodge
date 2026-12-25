"""Builder for the render-only overview (first-paint) binary artifact."""

from __future__ import annotations

import hashlib
from typing import Any

from sqlmodel import Session

from backend.core.network.projections.binary.build_control import checkpoint
from backend.core.network.projections.binary.constants import (
    NETWORK_GRAPH_BINARY_FORMAT,
    NETWORK_GRAPH_BINARY_OVERVIEW_EDGE_COUNT,
)
from backend.core.network.projections.binary.exclusion import projection_artifact_exclusion
from backend.core.network.projections.binary.keys import _overview_artifact_key
from backend.core.network.projections.binary.open_analysis import (
    open_projection_analysis,
    with_open_metrics,
)
from backend.core.network.projections.binary.packing import (
    EDGE_EVIDENCE_CLASS_ARRAY,
    _array_bytes,
    _epoch_or_nan,
    _pack_payload,
    _projection_bounds,
    _signed_array_payload,
    _signed_array_type,
    _split_float64_values,
    _unsigned_array_payload,
    _unsigned_array_type,
)
from backend.core.network.projections.binary.queries import _OPEN_ENTITY_PREDICATE
from backend.core.network.projections.binary.read_authority import prepare_binary_read
from backend.core.network.projections.binary.space_queries import (
    _geo_full_projection_nodes_sql,
    space_artifact_fields,
    space_header_fields,
    space_total_node_count,
)
from backend.core.network.projections.windows.loader import (
    _full_projection_edges_sql,
    _full_projection_nodes_sql,
)
from backend.core.network.projections.windows.space import (
    SPACE_LNGLAT,
    SPACE_PROJECTION,
    Space,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection


def build_network_graph_binary_overview_artifact(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    space: Space = SPACE_PROJECTION,
) -> tuple[bytes, dict[str, Any]]:
    """Pack every node with only the arrays needed to paint the first frame."""

    prepare_binary_read(session, projection)
    is_geo = space == SPACE_LNGLAT
    node_rows = session.execute(
        _geo_full_projection_nodes_sql()
        if is_geo
        # The relational statement is shared with the per-caller JSON path;
        # packed artifacts are caller-independent, so THEY keep only open
        # records.
        else _full_projection_nodes_sql(extra_predicate=_OPEN_ENTITY_PREDICATE),
        {"projection_id": projection.id},
    ).all()
    checkpoint("nodes_loaded", 0, len(node_rows))
    edge_rows = session.execute(
        _full_projection_edges_sql(),
        {
            "projection_id": projection.id,
            "max_edges": min(
                projection.edge_count + 1,
                NETWORK_GRAPH_BINARY_OVERVIEW_EDGE_COUNT + 1,
            ),
        },
    ).all()
    checkpoint("edges_loaded", 0, len(edge_rows))

    entity_types: list[str] = []
    entity_type_codes: dict[str, int] = {}
    node_index_by_id: dict[Any, int] = {}
    node_x: list[float] = []
    node_y: list[float] = []
    node_degree: list[int] = []
    node_pagerank: list[float] = []
    node_community: list[int] = []
    node_mention_count: list[int] = []
    node_valid_from: list[float] = []
    node_valid_to: list[float] = []
    node_entity_type_code: list[int] = []
    type_counts: dict[str, int] = {}

    open_analysis = open_projection_analysis(session, projection)
    for row_number, row in enumerate(node_rows, 1):
        row = with_open_metrics(row, open_analysis)
        node_index_by_id[row.entity_id] = len(node_x)
        entity_type = str(row.entity_type)
        entity_type_code = entity_type_codes.get(entity_type)
        if entity_type_code is None:
            entity_type_code = len(entity_types)
            entity_type_codes[entity_type] = entity_type_code
            entity_types.append(entity_type)
        type_counts[entity_type] = type_counts.get(entity_type, 0) + 1
        node_x.append(float(row.x))
        node_y.append(float(row.y))
        node_degree.append(int(row.degree or 0))
        node_pagerank.append(float(row.pagerank or 0.0))
        node_community.append(int(row.community or 0))
        node_mention_count.append(int(row.mention_count or 0))
        node_valid_from.append(_epoch_or_nan(getattr(row, "valid_from", None)))
        node_valid_to.append(_epoch_or_nan(getattr(row, "valid_to", None)))
        node_entity_type_code.append(entity_type_code)
        if row_number % 1024 == 0 or row_number == len(node_rows):
            checkpoint("nodes_packed", row_number, len(node_rows))

    relationship_types: list[str] = []
    relationship_type_codes: dict[str, int] = {}
    edge_source_index: list[int] = []
    edge_target_index: list[int] = []
    edge_lod_rank: list[int] = []
    edge_relationship_type_code: list[int] = []
    edge_evidence_class: list[int] = []
    edge_valid_from: list[float] = []
    edge_valid_to: list[float] = []
    relationship_type_counts: dict[str, int] = {}

    packed_edge_rows = edge_rows[:NETWORK_GRAPH_BINARY_OVERVIEW_EDGE_COUNT]
    packed_edge_total = len(packed_edge_rows)
    for row_number, row in enumerate(packed_edge_rows, 1):
        source_index = node_index_by_id.get(row.from_entity_id)
        target_index = node_index_by_id.get(row.to_entity_id)
        if source_index is None or target_index is None:
            continue
        relationship_type = str(row.relationship_type)
        relationship_type_code = relationship_type_codes.get(relationship_type)
        if relationship_type_code is None:
            relationship_type_code = len(relationship_types)
            relationship_type_codes[relationship_type] = relationship_type_code
            relationship_types.append(relationship_type)
        relationship_type_counts[relationship_type] = (
            relationship_type_counts.get(relationship_type, 0) + 1
        )
        edge_source_index.append(source_index)
        edge_target_index.append(target_index)
        edge_lod_rank.append(int(row.lod_rank or 0))
        edge_relationship_type_code.append(relationship_type_code)
        edge_evidence_class.append(1 if row.evidence_class else 0)
        edge_valid_from.append(_epoch_or_nan(row.valid_from))
        edge_valid_to.append(_epoch_or_nan(row.valid_to))
        if row_number % 1024 == 0 or row_number == packed_edge_total:
            checkpoint(
                "edges_packed",
                row_number,
                packed_edge_total,
            )

    node_count = len(node_x)
    edge_count = len(edge_source_index)
    # Relational totals count open records only: the packed counts in this
    # same header exclude restricted records, so a raw stored total beside
    # them is a subtraction that says exactly how many entities are restricted. The
    # geographic space keeps its long-standing project-wide accounting
    # (``space_total_node_count`` documents the rule it is emitted under).
    if is_geo:
        total_node_count = space_total_node_count(session, projection, space)
        total_edge_count = max(
            0,
            projection.edge_count
            - projection_artifact_exclusion(session, projection=projection).edge_count,
        )
    else:
        exclusion = projection_artifact_exclusion(session, projection=projection)
        total_node_count = max(0, projection.node_count - exclusion.count)
        total_edge_count = max(0, projection.edge_count - exclusion.edge_count)
    packed_x, packed_x_low = _split_float64_values(node_x) if is_geo else (node_x, [])
    packed_y, packed_y_low = _split_float64_values(node_y) if is_geo else (node_y, [])
    header = {
        "format": NETWORK_GRAPH_BINARY_FORMAT,
        **space_header_fields(session, projection=projection, space=space),
        "graph_signature": projection.graph_signature,
        "layout_algorithm": projection.layout_algorithm,
        "projection_id": str(projection.id),
        "project_id": str(projection.project_id),
        "render_mode": "overview",
        "interaction_ready": False,
        "node_count": node_count,
        "edge_count": edge_count,
        "total_node_count": total_node_count,
        "total_edge_count": total_edge_count,
        "community_count": (
            len(open_analysis.communities)
            if open_analysis is not None
            else projection.community_count
        ),
        "entity_types": entity_types,
        "relationship_types": relationship_types,
        "type_counts": type_counts,
        "relationship_type_counts": relationship_type_counts,
        "bounds": _projection_bounds(node_x, node_y),
        "metric_max": {
            "degree": max(node_degree, default=0),
            "pagerank": max(node_pagerank, default=0.0),
            "mention_count": max(node_mention_count, default=0),
        },
        "graph_window": {
            "mode": "overview",
            "max_nodes": node_count,
            "max_edges": NETWORK_GRAPH_BINARY_OVERVIEW_EDGE_COUNT,
            "has_more_nodes": False,
            "has_more_edges": total_edge_count > edge_count,
        },
        "arrays": [
            ["node_x", "float32", node_count],
            ["node_y", "float32", node_count],
            *(
                [
                    ["node_x_low", "float32", node_count],
                    ["node_y_low", "float32", node_count],
                ]
                if is_geo
                else []
            ),
            ["node_degree", _unsigned_array_type(node_degree), node_count],
            ["node_pagerank", "float32", node_count],
            ["node_community", _signed_array_type(node_community), node_count],
            ["node_mention_count", _unsigned_array_type(node_mention_count), node_count],
            [
                "node_entity_type_code",
                _unsigned_array_type(node_entity_type_code),
                node_count,
            ],
            ["node_valid_from", "float64", node_count],
            ["node_valid_to", "float64", node_count],
            ["edge_source_index", "uint32", edge_count],
            ["edge_target_index", "uint32", edge_count],
            ["edge_lod_rank", "uint32", edge_count],
            [
                "edge_relationship_type_code",
                _unsigned_array_type(edge_relationship_type_code),
                edge_count,
            ],
            ["edge_valid_from", "float64", edge_count],
            ["edge_valid_to", "float64", edge_count],
            [EDGE_EVIDENCE_CLASS_ARRAY, "uint8", edge_count],
        ],
    }
    payload_arrays = [
        ("float32", _array_bytes("f", packed_x)),
        ("float32", _array_bytes("f", packed_y)),
        *(
            [
                ("float32", _array_bytes("f", packed_x_low)),
                ("float32", _array_bytes("f", packed_y_low)),
            ]
            if is_geo
            else []
        ),
        _unsigned_array_payload(node_degree),
        ("float32", _array_bytes("f", node_pagerank)),
        _signed_array_payload(node_community),
        _unsigned_array_payload(node_mention_count),
        _unsigned_array_payload(node_entity_type_code),
        ("float64", _array_bytes("d", node_valid_from)),
        ("float64", _array_bytes("d", node_valid_to)),
        ("uint32", _array_bytes("I", edge_source_index)),
        ("uint32", _array_bytes("I", edge_target_index)),
        ("uint32", _array_bytes("I", edge_lod_rank)),
        _unsigned_array_payload(edge_relationship_type_code),
        ("float64", _array_bytes("d", edge_valid_from)),
        ("float64", _array_bytes("d", edge_valid_to)),
        ("uint8", _array_bytes("B", edge_evidence_class)),
    ]
    data = _pack_payload(header, payload_arrays)
    sha256 = hashlib.sha256(data).hexdigest()
    artifact = {
        "format": NETWORK_GRAPH_BINARY_FORMAT,
        "blob_key": _overview_artifact_key(projection, sha256, space=space),
        "byte_size": len(data),
        "sha256": sha256,
        "projection_id": str(projection.id),
        "node_count": node_count,
        "edge_count": edge_count,
        "include_labels": False,
        "node_id_encoding": "none",
        "render_mode": "overview",
        "graph_signature": projection.graph_signature,
        "layout_algorithm": projection.layout_algorithm,
        **space_artifact_fields(projection, space=space),
    }
    return data, artifact
