"""Builder for the full-projection packed binary render artifact.

One builder, two coordinate spaces. Unlike the window artifacts -- where the
geographic read is node-first over a bounding box and shares nothing with the
relational global top-N -- the full artifact is "every node, once" in both
spaces. The only differences are which coordinate columns are read, which
nodes qualify (geography admits only PLACED ones), and that geographic
coordinates are packed as a float64 high/low split rather than plain float32.
Splitting that into a second builder would duplicate three hundred lines to
vary a SELECT list.
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any, cast

from sqlmodel import Session

from backend.core.network.projections.binary.build_control import checkpoint
from backend.core.network.projections.binary.builders_full_streaming import (
    build_network_graph_binary_artifact_stream,
)
from backend.core.network.projections.binary.color_property import color_property_for_rows
from backend.core.network.projections.binary.constants import (
    COLOR_PROPERTY_HEADER_KEY,
    NETWORK_GRAPH_BINARY_FORMAT,
)
from backend.core.network.projections.binary.keys import _artifact_key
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


def build_network_graph_binary_artifact(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    include_labels: bool = True,
    space: Space = SPACE_PROJECTION,
    color_property: str | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Pack full projection rows into a fixed-order typed-array payload.

    ``color_property`` names a declared property to encode over the nodes this
    artifact packs. ``None`` -- every request that did not ask for one -- packs
    exactly the bytes this builder packed before colouring existed: no header
    key, no array, nothing to invalidate.
    """

    prepare_binary_read(session, projection)
    if not include_labels and color_property is None and space == SPACE_PROJECTION:
        streamed = build_network_graph_binary_artifact_stream(session, projection=projection)
        try:
            return streamed.read(), streamed.artifact
        finally:
            streamed.cleanup()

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
    packed_color_property = color_property_for_rows(
        session,
        projection=projection,
        key=color_property,
        node_rows=node_rows,
    )
    edge_rows = session.execute(
        _full_projection_edges_sql(),
        {
            "projection_id": projection.id,
            "max_edges": projection.edge_count + 1,
        },
    ).all()
    checkpoint("edges_loaded", 0, len(edge_rows))

    node_ids: list[str] = []
    node_labels: list[str] = []
    node_index_by_id: dict[Any, int] = {}
    entity_types: list[str] = []
    entity_type_codes: dict[str, int] = {}
    node_x: list[float] = []
    node_uuid_bytes = bytearray()
    node_y: list[float] = []
    node_degree: list[int] = []
    node_pagerank: list[float] = []
    node_betweenness: list[float] = []
    node_community: list[int] = []
    node_lod_rank: list[int] = []
    node_mention_count: list[int] = []
    node_source_document_count: list[int] = []
    node_valid_from: list[float] = []
    node_valid_to: list[float] = []
    node_entity_type_code: list[int] = []
    type_counts: dict[str, int] = {}

    open_analysis = open_projection_analysis(session, projection)
    for row_number, row in enumerate(node_rows, 1):
        row = with_open_metrics(row, open_analysis)
        node_index_by_id[row.entity_id] = len(node_ids)
        node_id = str(row.entity_id)
        node_ids.append(node_id)
        if not include_labels:
            node_uuid_bytes.extend(uuid.UUID(node_id).bytes)
        if include_labels:
            node_labels.append(str(row.canonical_name or node_id))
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
        node_betweenness.append(float(row.betweenness or 0.0))
        node_community.append(int(row.community or 0))
        node_lod_rank.append(int(row.lod_rank or 0))
        node_mention_count.append(int(row.mention_count or 0))
        node_source_document_count.append(int(row.source_document_count or 0))
        node_valid_from.append(_epoch_or_nan(getattr(row, "valid_from", None)))
        node_valid_to.append(_epoch_or_nan(getattr(row, "valid_to", None)))
        node_entity_type_code.append(entity_type_code)
        if row_number % 1024 == 0 or row_number == len(node_rows):
            checkpoint("nodes_packed", row_number, len(node_rows))

    edge_ids: list[str] = []
    relationship_types: list[str] = []
    relationship_type_codes: dict[str, int] = {}
    edge_source_index: list[int] = []
    edge_target_index: list[int] = []
    edge_lod_rank: list[int] = []
    edge_source_community: list[int] = []
    edge_target_community: list[int] = []
    edge_relationship_type_code: list[int] = []
    edge_intra_community: list[int] = []
    edge_evidence_class: list[int] = []
    # Valid-time bounds as float64 epoch seconds; NaN = unbounded on that
    # side (float arrays cannot carry None, and NaN survives the wire).
    edge_valid_from: list[float] = []
    edge_valid_to: list[float] = []
    relationship_type_counts: dict[str, int] = {}

    for row_number, row in enumerate(edge_rows, 1):
        row = with_open_metrics(row, open_analysis)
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
        if include_labels:
            edge_ids.append(str(row.relationship_id))
        edge_source_index.append(source_index)
        edge_target_index.append(target_index)
        edge_lod_rank.append(int(row.lod_rank or 0))
        edge_source_community.append(int(row.source_community or 0))
        edge_target_community.append(int(row.target_community or 0))
        edge_relationship_type_code.append(relationship_type_code)
        edge_intra_community.append(1 if row.intra_community else 0)
        edge_evidence_class.append(1 if row.evidence_class else 0)
        edge_valid_from.append(_epoch_or_nan(row.valid_from))
        edge_valid_to.append(_epoch_or_nan(row.valid_to))
        if row_number % 1024 == 0 or row_number == len(edge_rows):
            checkpoint("edges_packed", row_number, len(edge_rows))

    packed_x, packed_x_low = _split_float64_values(node_x) if is_geo else (node_x, [])
    packed_y, packed_y_low = _split_float64_values(node_y) if is_geo else (node_y, [])
    header = {
        "format": NETWORK_GRAPH_BINARY_FORMAT,
        **space_header_fields(session, projection=projection, space=space),
        "graph_signature": projection.graph_signature,
        "layout_algorithm": projection.layout_algorithm,
        "projection_id": str(projection.id),
        "project_id": str(projection.project_id),
        "node_count": len(node_ids),
        "edge_count": len(edge_source_index),
        "community_count": (
            len(open_analysis.communities)
            if open_analysis is not None
            else projection.community_count
        ),
        "entity_types": entity_types,
        "relationship_types": relationship_types,
        "type_counts": type_counts,
        "relationship_type_counts": relationship_type_counts,
        # Bounds come from the true coordinates, not the packed high parts, so
        # a camera framed on them cannot cut a facility off at the edge.
        "bounds": _projection_bounds(node_x, node_y),
        "metric_max": {
            "degree": max(node_degree, default=0),
            "pagerank": max(node_pagerank, default=0.0),
            "betweenness": max(node_betweenness, default=0.0),
            "mention_count": max(node_mention_count, default=0),
        },
        "arrays": [
            ["node_x", "float32", len(node_ids)],
            ["node_y", "float32", len(node_ids)],
            *(
                [
                    ["node_x_low", "float32", len(node_ids)],
                    ["node_y_low", "float32", len(node_ids)],
                ]
                if is_geo
                else []
            ),
            ["node_degree", _unsigned_array_type(node_degree), len(node_ids)],
            ["node_pagerank", "float32", len(node_ids)],
            ["node_betweenness", "float32", len(node_ids)],
            ["node_community", _signed_array_type(node_community), len(node_ids)],
            ["node_lod_rank", "uint32", len(node_ids)],
            ["node_mention_count", _unsigned_array_type(node_mention_count), len(node_ids)],
            [
                "node_source_document_count",
                _unsigned_array_type(node_source_document_count),
                len(node_ids),
            ],
            [
                "node_entity_type_code",
                _unsigned_array_type(node_entity_type_code),
                len(node_ids),
            ],
            ["node_valid_from", "float64", len(node_ids)],
            ["node_valid_to", "float64", len(node_ids)],
            # The one CONDITIONAL array, placed with the node arrays so
            # `edge_evidence_class` stays last in every builder.
            *([packed_color_property.array_spec] if packed_color_property is not None else []),
            ["edge_source_index", "uint32", len(edge_source_index)],
            ["edge_target_index", "uint32", len(edge_source_index)],
            ["edge_lod_rank", "uint32", len(edge_source_index)],
            [
                "edge_source_community",
                _signed_array_type(edge_source_community),
                len(edge_source_index),
            ],
            [
                "edge_target_community",
                _signed_array_type(edge_target_community),
                len(edge_source_index),
            ],
            [
                "edge_relationship_type_code",
                _unsigned_array_type(edge_relationship_type_code),
                len(edge_source_index),
            ],
            ["edge_intra_community", "uint8", len(edge_source_index)],
            ["edge_valid_from", "float64", len(edge_source_index)],
            ["edge_valid_to", "float64", len(edge_source_index)],
            # Appended LAST, in every builder. `readArrays` walks
            # `header.arrays` sequentially, so appending is safe and
            # reordering silently misreads every array after the move.
            [EDGE_EVIDENCE_CLASS_ARRAY, "uint8", len(edge_source_index)],
        ],
    }
    if packed_color_property is not None:
        header[COLOR_PROPERTY_HEADER_KEY] = packed_color_property.header
    if include_labels:
        header["node_ids"] = node_ids
        header["node_labels"] = node_labels
        header["edge_ids"] = edge_ids
    else:
        header["node_id_encoding"] = "uuid16"
        cast(list[list[object]], header["arrays"]).insert(
            0,
            ["node_uuid", "uint8", len(node_uuid_bytes)],
        )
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
        ("float32", _array_bytes("f", node_betweenness)),
        _signed_array_payload(node_community),
        ("uint32", _array_bytes("I", node_lod_rank)),
        _unsigned_array_payload(node_mention_count),
        _unsigned_array_payload(node_source_document_count),
        _unsigned_array_payload(node_entity_type_code),
        ("float64", _array_bytes("d", node_valid_from)),
        ("float64", _array_bytes("d", node_valid_to)),
        *([packed_color_property.payload] if packed_color_property is not None else []),
        ("uint32", _array_bytes("I", edge_source_index)),
        ("uint32", _array_bytes("I", edge_target_index)),
        ("uint32", _array_bytes("I", edge_lod_rank)),
        _signed_array_payload(edge_source_community),
        _signed_array_payload(edge_target_community),
        _unsigned_array_payload(edge_relationship_type_code),
        ("uint8", _array_bytes("B", edge_intra_community)),
        ("float64", _array_bytes("d", edge_valid_from)),
        ("float64", _array_bytes("d", edge_valid_to)),
        ("uint8", _array_bytes("B", edge_evidence_class)),
    ]
    if not include_labels:
        payload_arrays.insert(0, ("uint8", bytes(node_uuid_bytes)))
    data = _pack_payload(
        header,
        payload_arrays,
    )
    sha256 = hashlib.sha256(data).hexdigest()
    artifact = {
        "format": NETWORK_GRAPH_BINARY_FORMAT,
        "blob_key": _artifact_key(
            projection,
            sha256,
            space=space,
            color_property=color_property,
        ),
        "byte_size": len(data),
        "sha256": sha256,
        "projection_id": str(projection.id),
        "node_count": len(node_ids),
        "edge_count": len(edge_source_index),
        "include_labels": include_labels,
        "node_id_encoding": "array" if include_labels else "uuid16",
        "graph_signature": projection.graph_signature,
        "layout_algorithm": projection.layout_algorithm,
        # Recorded ONLY when a property was named, so an uncoloured artifact's
        # metadata entry is the dict it has always been and every warm one
        # still satisfies its predicate.
        **({"color_property_key": color_property} if color_property is not None else {}),
        **space_artifact_fields(projection, space=space),
    }
    return data, artifact
