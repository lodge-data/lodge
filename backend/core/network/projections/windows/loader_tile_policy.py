"""Operation and public-release filtering for graph windows and tiles.

Row-level security has already removed every record the caller may not read
from a window's rows. A window disclosed for another operation (a published
snapshot exports it) or served to the public through a published app or an
embed (which requires ``embed``) must also leave out the records whose
requirement for that operation the caller does not meet. A plain signed-in
read asks nothing here.
"""

from __future__ import annotations

import uuid
from collections import Counter
from dataclasses import replace
from typing import Any

from sqlmodel import Session

from backend.core.network.projections.contracts import ProjectedGraphWindow
from backend.core.network.projections.gated_counts import project_has_record_access
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.record_admission import (
    operation_denials,
    required_operations,
)
from backend.modules.permissions.data_access.rules import AccessOperation
from backend.modules.permissions.disclosure import is_public_disclosure


def _whole_target_denials(
    session: Session,
    projection: NetworkGraphProjection,
    kind: AssetKind,
    ids: list[uuid.UUID],
    operation: AccessOperation,
) -> set[uuid.UUID]:
    if not ids:
        return set()
    return {
        target
        for target, names in operation_denials(
            session, projection.project_id, kind, ids, operation
        ).items()
        if "" in names
    }


def operation_hidden_records(
    session: Session,
    projection: NetworkGraphProjection,
    *,
    entity_ids: list[uuid.UUID],
    relationship_ids: list[uuid.UUID],
    operation: AccessOperation = "read",
) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """Readable entities and relationships ``operation`` must leave out.

    ``operation`` plus ``embed`` inside public disclosure. Nothing is asked for
    a plain signed-in read or when the project's graph is unrestricted (no
    operation requirement can exist then); otherwise one batched check per
    record kind and required operation.
    """
    if not required_operations(operation):
        return set(), set()
    if not project_has_record_access(session, projection.project_id):
        return set(), set()
    return (
        _whole_target_denials(session, projection, AssetKind.ENTITY, entity_ids, operation),
        _whole_target_denials(
            session, projection, AssetKind.RELATIONSHIP, relationship_ids, operation
        ),
    )


def filter_public_compact_window(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    window: ProjectedGraphWindow,
) -> ProjectedGraphWindow:
    """``window`` without embed-refused nodes, their edges, and refused edges.

    Compact nodes carry the entity id in slot zero; compact edges carry the
    relationship id in slot zero and the endpoints in slots one and two. The
    edge index in slot four and every count are recomputed after filtering.
    """
    if not is_public_disclosure() or (not window.nodes and not window.edges):
        return window
    hidden_entities, hidden_relationships = operation_hidden_records(
        session,
        projection,
        entity_ids=[uuid.UUID(str(node[0])) for node in window.nodes],
        relationship_ids=[uuid.UUID(str(edge[0])) for edge in window.edges],
    )
    if not hidden_entities and not hidden_relationships:
        return window
    hidden_nodes = {str(entity_id) for entity_id in hidden_entities}
    hidden_edges = {str(relationship_id) for relationship_id in hidden_relationships}
    nodes = [node for node in window.nodes if str(node[0]) not in hidden_nodes]
    kept: list[list[Any]] = [
        edge
        for edge in window.edges
        if str(edge[0]) not in hidden_edges
        and str(edge[1]) not in hidden_nodes
        and str(edge[2]) not in hidden_nodes
    ]
    edges = [[*edge[:4], index, *edge[5:]] for index, edge in enumerate(kept)]
    return replace(
        window,
        nodes=nodes,
        edges=edges,
        type_counts={"entity": len(nodes)} if nodes else {},
        relationship_type_counts=dict(Counter(str(edge[3]) for edge in edges)),
        has_more_nodes=window.has_more_nodes and len(nodes) >= window.max_nodes,
        has_more_edges=window.has_more_edges and len(edges) >= window.max_edges,
    )


__all__ = ["filter_public_compact_window", "operation_hidden_records"]
