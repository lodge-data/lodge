"""Graph response builder for network API routes."""

from __future__ import annotations

import threading
import uuid
from typing import Sequence

from fastapi import HTTPException
from sqlalchemy import text

from backend.api.deps import get_session
from backend.api.network.projection_state import (
    _blocked_graph_response,
    _enqueue_projection_recompute,
    _network_projection_meta,
    _projection_status,
)
from backend.core.network.projections import (
    load_projected_graph_tile,
    load_projected_graph_window,
    projection_window_meta,
)
from backend.core.network.projections.gated_counts import gated_projection_counts
from backend.models.projects.projects import Project
from backend.modules.ontology.property_filters import PropertyFilter

VIEWPORT_STATEMENT_TIMEOUT_MS = 15_000


class GraphRequestCancelled(Exception):
    """The HTTP client left before its graph query started."""


class GraphQueryControl:
    """Cancel the active psycopg query from the request's async task."""

    def __init__(self) -> None:
        self._cancelled = threading.Event()
        self._lock = threading.Lock()
        self._connection = None

    def bind(self, session) -> None:
        connection = session.connection().connection
        raw_connection = getattr(connection, "driver_connection", connection)
        with self._lock:
            if self._cancelled.is_set():
                raise GraphRequestCancelled
            self._connection = raw_connection

    def cancel(self) -> None:
        self._cancelled.set()
        with self._lock:
            connection = self._connection
            if connection is None:
                return
            connection.cancel()

    def release(self) -> None:
        with self._lock:
            self._connection = None


def _build_graph_response(
    project_id: uuid.UUID,
    entity_types: list[str] | None,
    relationship_types: list[str] | None,
    min_mention_count: int,
    max_nodes: int,
    max_edges: int,
    center_entity_ids: list[uuid.UUID],
    hops: int,
    caller_capabilities: frozenset[str],
    bbox: tuple[float, float, float, float] | None = None,
    compact: bool = False,
    tile: bool = False,
    property_filters: Sequence[PropertyFilter] | None = None,
    *,
    include_totals: bool = True,
    query_control: GraphQueryControl | None = None,
) -> dict:
    """Load a projection-backed graph window. Runs in thread pool.

    ``caller_capabilities`` decides only whether the caller may queue a
    projection recompute; which records the window holds is decided by the
    governed session.
    """
    graph_projection_status = "filtered"
    graph_projection = None
    current_signature: str | None = None
    with get_session() as session:
        if query_control is not None:
            query_control.bind(session)
        if tile:
            session.execute(
                text("SELECT set_config('statement_timeout', :timeout, true)"),
                {"timeout": f"{VIEWPORT_STATEMENT_TIMEOUT_MS}ms"},
            )
        project = session.get(Project, project_id)
        tenant_id = project.tenant_id if project is not None else None
        can_recompute = "ontology.data.write" in caller_capabilities
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        # Filtered requests (entity/relationship types, mention floor, typed
        # property predicates) serve LIVE from the fresh projection: positions
        # come from the precomputed layout and the window queries apply the
        # filters as indexed SQL over its node set - no CPU relayout. Only a
        # stale/missing projection blocks (below), same as unfiltered requests.
        graph_projection, graph_projection_status, current_signature = _projection_status(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            validate_freshness=False,
        )
        if graph_projection is not None and graph_projection_status == "fresh":
            if tile and bbox is not None and not center_entity_ids:
                window = load_projected_graph_tile(
                    session,
                    projection=graph_projection,
                    bbox=bbox,
                    max_nodes=max_nodes,
                    max_edges=max_edges,
                    entity_types=entity_types,
                    relationship_types=relationship_types,
                    min_mention_count=min_mention_count,
                    property_filters=property_filters,
                )
            else:
                window = load_projected_graph_window(
                    session,
                    projection=graph_projection,
                    max_nodes=max_nodes,
                    max_edges=max_edges,
                    entity_types=entity_types,
                    relationship_types=relationship_types,
                    min_mention_count=min_mention_count,
                    property_filters=property_filters,
                    center_entity_ids=center_entity_ids,
                    hops=hops,
                    bbox=bbox,
                    compact=compact,
                )
            window_counts = (
                gated_projection_counts(session, graph_projection) if include_totals else None
            )
            return {
                "nodes": window.nodes,
                "edges": window.edges,
                "meta": {
                    # Counted over the records this caller may count. Read raw
                    # off the projection row, differenced against the window's
                    # own type counts, they would say how much is hidden.
                    **(
                        {
                            "total_entities": window_counts.entities,
                            "total_relationships": window_counts.relationships,
                            "communities_detected": window_counts.communities,
                        }
                        if window_counts is not None
                        else {}
                    ),
                    "returned_nodes": len(window.nodes),
                    "returned_edges": len(window.edges),
                    "type_counts": window.type_counts,
                    "relationship_type_counts": window.relationship_type_counts,
                    "graph_window": projection_window_meta(window),
                    "graph_projection": _network_projection_meta(
                        session,
                        project_id=project_id,
                        tenant_id=tenant_id,
                        projection=graph_projection,
                        status=graph_projection_status,
                        current_signature=current_signature,
                        can_recompute=can_recompute,
                    ),
                },
            }
        execution = (
            _enqueue_projection_recompute(
                session,
                project=project,
                source=f"network_workspace_{graph_projection_status}",
                reader_poll=True,
            )
            if can_recompute
            else None
        )
        if execution is not None:
            session.commit()
        return _blocked_graph_response(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            projection=graph_projection,
            status=graph_projection_status,
            current_signature=current_signature,
            can_recompute=can_recompute,
            execution=execution,
            max_nodes=max_nodes,
            max_edges=max_edges,
            center_entity_ids=center_entity_ids,
            hops=hops,
            include_totals=include_totals,
        )


__all__ = ["GraphQueryControl", "GraphRequestCancelled", "_build_graph_response"]
