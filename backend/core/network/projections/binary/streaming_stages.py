"""Indexed transaction-local inputs for complete binary graph exports."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.binary.queries import node_render_order
from backend.core.network.projections.binary.streaming_queries import (
    _EDGES_SELECTION_SOURCE,
    _NODES_SQL_SOURCE,
    _OVERVIEW_EDGES_SELECTION_SOURCE,
)
from backend.core.ontology.logical_relationships import (
    SELECTED_EDGE_BOUNDS_RELATION,
    network_relationship_bounds_sql,
)
from backend.modules.asset_graph.runtime.deadline import graph_sql_stage

STAGED_NODES_SQL = text("SELECT * FROM pg_temp.lodge_binary_nodes ORDER BY node_index")


@contextmanager
def full_read_stages(
    session: Session,
    projection_id: uuid.UUID,
    *,
    progress_callback: Callable[..., None] | None = None,
) -> Iterator[None]:
    """Build each input once, retaining caller state if a read fails.

    Savepoint rollback removes temporary relations on failure. Successful reads
    drop them explicitly; ON COMMIT DROP also covers transaction termination.
    """
    parameters = {"projection_id": projection_id}

    def execute(stage: str, sql: str) -> None:
        if progress_callback is not None:
            progress_callback(stage, items=0, total=1, current_sql=stage, force=True)
        with graph_sql_stage(stage):
            session.execute(text(sql), parameters)
        if progress_callback is not None:
            progress_callback(stage, items=1, total=1, current_sql=stage, force=True)

    with session.begin_nested():
        execute(
            "binary_node_prepare",
            "CREATE TEMP TABLE lodge_binary_nodes ON COMMIT DROP AS "
            f"SELECT visible.*, row_number() OVER (ORDER BY {node_render_order()})-1 AS node_index "
            f"FROM ({_NODES_SQL_SOURCE}) visible",
        )
        execute("binary_node_index", "CREATE UNIQUE INDEX ON lodge_binary_nodes(entity_id)")
        execute("binary_node_statistics", "ANALYZE lodge_binary_nodes")
        execute(
            "binary_edge_prepare",
            "CREATE TEMP TABLE network_selected_edges ON COMMIT DROP AS " + _EDGES_SELECTION_SOURCE,
        )
        execute("binary_edge_index", "CREATE INDEX ON network_selected_edges(relationship_id)")
        execute("binary_edge_statistics", "ANALYZE network_selected_edges")
        _stage_edge_bounds(execute)
        yield
        execute(
            "binary_stage_cleanup",
            f"DROP TABLE pg_temp.{SELECTED_EDGE_BOUNDS_RELATION}, "
            "pg_temp.network_selected_edges, pg_temp.lodge_binary_nodes",
        )


def _stage_edge_bounds(execute: Callable[[str, str], None]) -> None:
    """Materialize the temporal hull for the staged selection.

    The hull aggregates every bundled observation behind the selection. Staging
    it keeps that aggregation and the sorted edge read in separate statements,
    so neither carries the other's cost into the per-statement cap.
    """
    execute(
        "binary_edge_bounds",
        f"CREATE TEMP TABLE {SELECTED_EDGE_BOUNDS_RELATION} ON COMMIT DROP AS "
        + network_relationship_bounds_sql(),
    )
    execute(
        "binary_edge_bounds_index",
        f"CREATE UNIQUE INDEX ON {SELECTED_EDGE_BOUNDS_RELATION}(id)",
    )
    execute("binary_edge_bounds_statistics", f"ANALYZE {SELECTED_EDGE_BOUNDS_RELATION}")


@contextmanager
def overview_read_stages(
    session: Session,
    projection_id: uuid.UUID,
    *,
    max_edges: int,
    progress_callback: Callable[..., None] | None = None,
) -> Iterator[None]:
    """Stage the first-paint edge selection and its hull, then hand back the read.

    The overview picks its edges by ranking every projection node, which is a
    whole-projection statement in its own right. Staged here it shares the full
    export's relations and read statement, so the sorted read is an indexed
    join no matter which artifact asked for it.
    """
    parameters = {"projection_id": projection_id, "max_edges": max_edges}

    def execute(stage: str, sql: str) -> None:
        if progress_callback is not None:
            progress_callback(stage, items=0, total=1, current_sql=stage, force=True)
        with graph_sql_stage(stage):
            session.execute(text(sql), parameters)
        if progress_callback is not None:
            progress_callback(stage, items=1, total=1, current_sql=stage, force=True)

    with session.begin_nested():
        execute(
            "binary_edge_prepare",
            "CREATE TEMP TABLE network_selected_edges ON COMMIT DROP AS "
            + _OVERVIEW_EDGES_SELECTION_SOURCE,
        )
        execute("binary_edge_index", "CREATE INDEX ON network_selected_edges(relationship_id)")
        execute("binary_edge_statistics", "ANALYZE network_selected_edges")
        _stage_edge_bounds(execute)
        yield
        execute(
            "binary_stage_cleanup",
            f"DROP TABLE pg_temp.{SELECTED_EDGE_BOUNDS_RELATION}, pg_temp.network_selected_edges",
        )
