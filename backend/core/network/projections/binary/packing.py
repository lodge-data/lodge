"""Typed-array packing helpers for the binary render artifact format.

``_pack_network_graph_rows`` is the ONE copy of the window row packer, in both
coordinate spaces. The two window QUERIES do not generalize -- a relational
window is a global top-N by ``lod_rank``, a geographic window is a node-first
viewport read -- so there are two window builders, but they emit the same
artifact shape and a second packer is how one of them ends up with an array
the client walks past. It lives here rather than in either builder because
both import it and neither may import the other.
"""

from __future__ import annotations

import json
import struct
import sys
import uuid
from array import array
from typing import TYPE_CHECKING, Any, Sequence, cast

from sqlmodel import Session

from backend.core.network.projections.binary.build_control import checkpoint
from backend.core.network.projections.binary.constants import (
    COLOR_PROPERTY_HEADER_KEY,
    NETWORK_GRAPH_BINARY_FORMAT,
    NETWORK_GRAPH_BINARY_MAGIC,
)
from backend.core.network.projections.binary.exclusion import projection_artifact_exclusion
from backend.core.network.projections.binary.open_analysis import (
    open_projection_analysis,
    with_open_metrics,
)
from backend.core.network.projections.binary.space_queries import space_header_fields
from backend.core.network.projections.windows.space import (
    SPACE_LNGLAT,
    SPACE_PROJECTION,
    Space,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection

if TYPE_CHECKING:  # pragma: no cover - import cycle: colour packing imports this module
    from backend.core.network.projections.binary.color_property import PackedColorProperty

# The one array every builder appends LAST. Named here rather than spelled in
# each builder because the public embed strips it by name, and a name that
# exists in five string literals is a name that will eventually disagree with
# itself in one of them.
EDGE_EVIDENCE_CLASS_ARRAY = "edge_evidence_class"


def _pack_payload(header: dict[str, Any], arrays: list[tuple[str, bytes]]) -> bytes:
    header_bytes = json.dumps(header, separators=(",", ":")).encode("utf-8")
    header_padding = (4 - (len(header_bytes) % 4)) % 4
    parts = [
        NETWORK_GRAPH_BINARY_MAGIC,
        struct.pack("<I", len(header_bytes)),
        header_bytes,
        b" " * header_padding,
    ]
    offset = len(NETWORK_GRAPH_BINARY_MAGIC) + 4 + len(header_bytes) + header_padding
    for array_type, data in arrays:
        if array_type != "uint8":
            padding = (4 - (offset % 4)) % 4
            if padding:
                parts.append(b"\0" * padding)
                offset += padding
        parts.append(data)
        offset += len(data)
    return b"".join(parts)


def _unsigned_array_type(values: list[int]) -> str:
    max_value = max(values, default=0)
    if max_value <= 255:
        return "uint8"
    if max_value <= 65_535:
        return "uint16"
    return "uint32"


def _projection_bounds(
    node_x: list[float],
    node_y: list[float],
) -> dict[str, float]:
    if not node_x or not node_y:
        return {"min_x": -1, "min_y": -1, "max_x": 1, "max_y": 1}
    return {
        "min_x": min(node_x),
        "min_y": min(node_y),
        "max_x": max(node_x),
        "max_y": max(node_y),
    }


def _signed_array_type(values: list[int]) -> str:
    if not values:
        return "int16"
    min_value = min(values)
    max_value = max(values)
    if min_value >= -32_768 and max_value <= 32_767:
        return "int16"
    return "int32"


def _unsigned_array_payload(values: list[int]) -> tuple[str, bytes]:
    array_type = _unsigned_array_type(values)
    typecode = "B" if array_type == "uint8" else "H" if array_type == "uint16" else "I"
    return array_type, _array_bytes(typecode, values)


def _signed_array_payload(values: list[int]) -> tuple[str, bytes]:
    array_type = _signed_array_type(values)
    typecode = "h" if array_type == "int16" else "i"
    return array_type, _array_bytes(typecode, values)


def _array_bytes(typecode: str, values: list[int] | list[float]) -> bytes:
    packed = array(typecode, values)
    if sys.byteorder != "little":
        packed.byteswap()
    return packed.tobytes()


def _epoch_or_nan(value) -> float:
    """Valid-time bound for float64 payload arrays; NaN = unbounded."""
    return value.timestamp() if value is not None else float("nan")


def _float64_split(value: float) -> tuple[float, float]:
    """Split a coordinate into a float32 high part and a float32 low residue.

    This is deck.gl's ``fp64LowPart``: the high part is what a float32 vertex
    attribute can hold, and the low part carries what it could not, so the
    shader's ``project_position(position, position64Low)`` reconstructs the
    double on the GPU.

    It is what geographic artifacts pack INSTEAD of offsets from a per-artifact
    origin. ``COORDINATE_SYSTEM.LNGLAT_OFFSETS`` is not a precision trick: it
    is a first-order expansion of the Mercator scale about the origin latitude
    (``project_offset_`` in @deck.gl/core dist/shaderlib/project/project.glsl.js),
    with no distance guard -- unlike the auto-offset path in the same file,
    which bails to exact Mercator past 0.25 degrees of latitude. Measured
    against true Mercator from a latitude-39 origin, that expansion is off by
    13 m at 1 degree, 1.6 km at 5 degrees, 12.8 km at 10 and 97 km at 20, so a
    CONUS artifact would draw northern facilities about a hundred kilometres
    south of where they are.

    The split is exact instead. A float32 high part leaves a residue below
    2^-24 of the value's exponent, and rounding THAT to float32 keeps 24 more
    bits: reconstruction of any coordinate in [-180, 180] lands within
    1.5e-14 degrees, about 1.6 nanometres. Cost is 4 bytes per coordinate.

    For the record of what the low part actually buys: float32 alone spaces
    CONUS longitudes (|lon| in [64, 128)) 2^-17 = 7.6e-6 degrees apart, which
    is 0.85 m at the equator and so up to 0.42 m of placement error, doubling
    to 1.7 m spacing past 128 degrees. That is the whole margin of a
    facility-level requirement spent on a storage format.
    """

    high = struct.unpack("<f", struct.pack("<f", value))[0]
    return high, value - high


def _split_float64_values(values: list[float]) -> tuple[list[float], list[float]]:
    """Split a coordinate column into its float32 high and low arrays."""

    high: list[float] = []
    low: list[float] = []
    for value in values:
        value_high, value_low = _float64_split(value)
        high.append(value_high)
        low.append(value_low)
    return high, low


def _pack_network_graph_rows(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    node_rows: Sequence[Any],
    edge_rows: Sequence[Any],
    include_labels: bool,
    space: Space = SPACE_PROJECTION,
    bbox: tuple[float, float, float, float] | None = None,
    in_bbox_placed_count: int | None = None,
    total_node_count: int | None = None,
    total_edge_count: int | None = None,
    graph_window: dict[str, Any] | None = None,
    color_property: "PackedColorProperty | None" = None,
) -> bytes:
    """Pack node and edge rows into the binary artifact, in either space.

    ``space`` changes three things and nothing else: the header says which
    coordinates these are, geographic coordinates are packed as a float64
    high/low split (``node_x_low``/``node_y_low``) because a float32 longitude
    quantizes to metres, and a bounding box is stated in the header.

    ``in_bbox_placed_count`` is how many placed nodes the box HOLDS, which is
    always at least the number packed. It is the "showing N of M in view"
    readout, so only a builder that actually counted them may pass it, and it
    is meaningless without the box it counts inside -- which is why it is
    rejected without one rather than defaulted to the packed count. A default
    of "however many I packed" cannot express truncation, which is the single
    thing the field exists to say.

    ``color_property`` arrives already encoded, from
    ``color_property.color_property_for_rows``. Passing ``None`` -- which every
    caller that did not name one does -- adds no header key and no array, so the
    default artifact is byte-for-byte what it was before colouring existed.
    """

    is_geo = space == SPACE_LNGLAT
    if in_bbox_placed_count is not None and bbox is None:
        raise ValueError("in_bbox_placed_count is only meaningful with a bounding box")

    node_ids: list[str] = []
    node_labels: list[str] = []
    node_index_by_id: dict[Any, int] = {}
    entity_types: list[str] = []
    entity_type_codes: dict[str, int] = {}
    node_x: list[float] = []
    node_uuid_bytes = bytearray()
    node_y: list[float] = []
    node_z: list[float] = []
    node_degree: list[int] = []
    node_pagerank: list[float] = []
    node_betweenness: list[float] = []
    node_community: list[int] = []
    node_lod_rank: list[int] = []
    node_mention_count: list[int] = []
    node_source_document_count: list[int] = []
    node_entity_type_code: list[int] = []
    node_valid_from: list[float] = []
    node_valid_to: list[float] = []
    type_counts: dict[str, int] = {}

    checkpoint("pack_nodes", 0, len(node_rows))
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
        if is_geo:
            # NaN, never 0, for a node whose ground height was never sampled.
            # Zero is a real elevation, so a 0 here would draw a Colorado
            # facility 1,700 m underground and look like data while doing it.
            # ``getattr`` because the relational selects have no such column and
            # must not grow one: this array exists only in geographic space.
            elevation = getattr(row, "z", None)
            node_z.append(float("nan") if elevation is None else float(elevation))
        node_degree.append(int(row.degree or 0))
        node_pagerank.append(float(row.pagerank or 0.0))
        node_betweenness.append(float(row.betweenness or 0.0))
        node_community.append(int(row.community or 0))
        node_lod_rank.append(int(row.lod_rank or 0))
        node_mention_count.append(int(row.mention_count or 0))
        node_source_document_count.append(int(row.source_document_count or 0))
        node_entity_type_code.append(entity_type_code)
        # Valid-time window off the entity columns; NaN = unbounded, the same
        # convention as the edge arrays so one client predicate serves both.
        node_valid_from.append(_epoch_or_nan(getattr(row, "valid_from", None)))
        node_valid_to.append(_epoch_or_nan(getattr(row, "valid_to", None)))
        if row_number % 1024 == 0 or row_number == len(node_rows):
            checkpoint("pack_nodes", row_number, len(node_rows))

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
    edge_valid_from: list[float] = []
    edge_valid_to: list[float] = []
    relationship_type_counts: dict[str, int] = {}

    checkpoint("pack_edges", 0, len(edge_rows))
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
            checkpoint("pack_edges", row_number, len(edge_rows))

    packed_x, packed_x_low = _split_float64_values(node_x) if is_geo else (node_x, [])
    packed_y, packed_y_low = _split_float64_values(node_y) if is_geo else (node_y, [])
    space_fields = space_header_fields(session, projection=projection, space=space)
    if is_geo:
        total_node_count = space_fields["geo_placement"]["placed"]
        total_edge_count = max(
            0,
            projection.edge_count
            - projection_artifact_exclusion(session, projection=projection).edge_count,
        )
    header: dict[str, Any] = {
        "format": NETWORK_GRAPH_BINARY_FORMAT,
        **space_fields,
        "graph_signature": projection.graph_signature,
        "layout_algorithm": projection.layout_algorithm,
        "projection_id": str(projection.id),
        "project_id": str(projection.project_id),
        "node_count": len(node_ids),
        "edge_count": len(edge_source_index),
        "total_node_count": total_node_count if total_node_count is not None else len(node_ids),
        "total_edge_count": total_edge_count
        if total_edge_count is not None
        else len(edge_source_index),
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
                    # Ground height under the mark, metres above SEA LEVEL
                    # (orthometric, as the DEM published it -- not ellipsoidal,
                    # which would be ~30 m out over North America), NaN where it
                    # is unknown. Beside the coordinates it belongs to
                    # rather than at the end, because ``edge_evidence_class``
                    # must stay last -- the public embed strips it by name and
                    # its test is written against that position.
                    ["node_z", "float32", len(node_ids)],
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
            # The one CONDITIONAL array. It sits with the other node arrays
            # rather than at the very end so ``edge_evidence_class`` stays last
            # in every builder, which is the invariant the public embed's
            # by-name strip and its test are written against.
            *([color_property.array_spec] if color_property is not None else []),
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
            [EDGE_EVIDENCE_CLASS_ARRAY, "uint8", len(edge_source_index)],
        ],
    }
    if color_property is not None:
        header[COLOR_PROPERTY_HEADER_KEY] = color_property.header
    if bbox is not None:
        header["bbox"] = {
            "min_lon": bbox[0],
            "min_lat": bbox[1],
            "max_lon": bbox[2],
            "max_lat": bbox[3],
        }
    if in_bbox_placed_count is not None:
        header["in_bbox_placed_count"] = in_bbox_placed_count
    if graph_window is not None:
        header["graph_window"] = graph_window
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
                ("float32", _array_bytes("f", node_z)),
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
        *([color_property.payload] if color_property is not None else []),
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
    return _pack_payload(header, payload_arrays)
