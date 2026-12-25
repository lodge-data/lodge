"""Builder for the UUID-only id-map binary artifact."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from sqlmodel import Session

from backend.core.network.projections.binary.build_control import checkpoint
from backend.core.network.projections.binary.constants import NETWORK_GRAPH_BINARY_FORMAT
from backend.core.network.projections.binary.exclusion import projection_artifact_exclusion
from backend.core.network.projections.binary.keys import _ids_artifact_key
from backend.core.network.projections.binary.open_analysis import open_projection_analysis
from backend.core.network.projections.binary.packing import _pack_payload
from backend.core.network.projections.binary.queries import _full_projection_node_ids_sql
from backend.core.network.projections.binary.read_authority import prepare_binary_read
from backend.core.network.projections.binary.space_queries import (
    _geo_full_projection_node_ids_sql,
    space_artifact_fields,
    space_header_fields,
    space_total_node_count,
)
from backend.core.network.projections.windows.space import (
    SPACE_LNGLAT,
    SPACE_PROJECTION,
    Space,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection


def build_network_graph_binary_ids_artifact(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    space: Space = SPACE_PROJECTION,
) -> tuple[bytes, dict[str, Any]]:
    """Pack node UUIDs and labels in projection render order without render arrays.

    The id map is an index into whichever artifact it accompanies, so it has to
    be built in the same space: the geographic overview packs only placed nodes
    ranked geographically, and a relational id map read against it would
    resolve every hover to a different facility.
    """

    prepare_binary_read(session, projection)
    is_geo = space == SPACE_LNGLAT
    rows = session.execute(
        _geo_full_projection_node_ids_sql() if is_geo else _full_projection_node_ids_sql(),
        {"projection_id": projection.id},
    ).all()
    checkpoint("nodes_loaded", 0, len(rows))
    # Relational totals count open records only (see ``builders_overview``):
    # the packed count in this header excludes restricted records, so a raw
    # stored total beside it discloses how many entities are restricted.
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
    node_uuid_bytes = bytearray()
    node_labels: list[str] = []
    for row_number, row in enumerate(rows, 1):
        node_uuid_bytes.extend(uuid.UUID(str(row.entity_id)).bytes)
        node_labels.append(str(row.canonical_name or row.entity_id))
        if row_number % 1024 == 0 or row_number == len(rows):
            checkpoint("nodes_packed", row_number, len(rows))
    node_count = len(rows)
    open_analysis = open_projection_analysis(session, projection)
    header = {
        "format": NETWORK_GRAPH_BINARY_FORMAT,
        **space_header_fields(session, projection=projection, space=space),
        "graph_signature": projection.graph_signature,
        "layout_algorithm": projection.layout_algorithm,
        "projection_id": str(projection.id),
        "project_id": str(projection.project_id),
        "render_mode": "id_map",
        "interaction_ready": True,
        "node_count": node_count,
        "edge_count": 0,
        "total_node_count": total_node_count,
        "total_edge_count": total_edge_count,
        "community_count": (
            len(open_analysis.communities)
            if open_analysis is not None
            else projection.community_count
        ),
        "entity_types": [],
        "relationship_types": [],
        "type_counts": {},
        "relationship_type_counts": {},
        "node_id_encoding": "uuid16",
        "node_labels": node_labels,
        # No `edge_evidence_class` here, and not an omission: the id map packs
        # no edge arrays at all -- `edge_count` is 0 by construction -- so a
        # zero-length evidence array would classify nothing.
        "arrays": [
            ["node_uuid", "uint8", len(node_uuid_bytes)],
        ],
    }
    data = _pack_payload(header, [("uint8", bytes(node_uuid_bytes))])
    sha256 = hashlib.sha256(data).hexdigest()
    artifact = {
        "format": NETWORK_GRAPH_BINARY_FORMAT,
        "blob_key": _ids_artifact_key(projection, sha256, space=space),
        "byte_size": len(data),
        "sha256": sha256,
        "projection_id": str(projection.id),
        "node_count": node_count,
        "edge_count": 0,
        "include_labels": True,
        "node_id_encoding": "uuid16",
        "render_mode": "id_map",
        "graph_signature": projection.graph_signature,
        "layout_algorithm": projection.layout_algorithm,
        **space_artifact_fields(projection, space=space),
    }
    return data, artifact
