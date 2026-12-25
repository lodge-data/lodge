"""Move a whole projection's topology in and out of PostgreSQL as dense arrays.

Python never holds a UUID for this path. PostgreSQL assigns every node a dense
index once, hands back edges as integer pairs, and takes coordinates back the
same way. That keeps a graph of a million nodes in tens of MB of numpy instead of
hundreds of MB of UUID objects, and it means the layout's node ordering is fixed by entity id --
the same graph always produces the same indices, and therefore the same
coordinates.
"""

from __future__ import annotations

import uuid
from time import perf_counter
from typing import Any, cast

import numpy as np
from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.engine import CursorResult
from sqlmodel import Session

from backend.core.network.projections.binary.streaming_queries import stream_full_read
from backend.core.network.projections.contracts import (
    _LAYOUT_EDGE_READ_CHUNK_ROWS,
    _LAYOUT_WRITE_CHUNK_ROWS,
)
from backend.modules.asset_graph.runtime.deadline import graph_sql_stage, record_graph_fetch_wait

_INDEX_TABLE = "network_graph_layout_node_index"

_EDGE_SQL = text(
    f"""
    SELECT source.idx, target.idx
    FROM network_graph_projection_edges edge
    JOIN {_INDEX_TABLE} source ON source.entity_id = edge.from_entity_id
    JOIN {_INDEX_TABLE} target ON target.entity_id = edge.to_entity_id
    WHERE edge.projection_id = :projection_id
      AND edge.from_entity_id <> edge.to_entity_id
    """
).bindparams(bindparam("projection_id", type_=PG_UUID(as_uuid=True)))

_WRITE_SQL = text(
    f"""
    UPDATE network_graph_projection_nodes AS node
    SET x = coordinates.x, y = coordinates.y, updated_at = now()
    FROM (
        SELECT index_row.entity_id,
               round(chunk.x::numeric, 3)::float8 AS x,
               round(chunk.y::numeric, 3)::float8 AS y
        FROM unnest(CAST(:xs AS float8[]), CAST(:ys AS float8[]))
             WITH ORDINALITY AS chunk(x, y, ordinality)
        JOIN {_INDEX_TABLE} index_row
          ON index_row.idx = :first_index + (chunk.ordinality - 1)
    ) AS coordinates
    WHERE node.projection_id = :projection_id
      AND node.entity_id = coordinates.entity_id
      AND (node.x IS DISTINCT FROM coordinates.x OR node.y IS DISTINCT FROM coordinates.y)
    """
).bindparams(bindparam("projection_id", type_=PG_UUID(as_uuid=True)))


def prepare_layout_node_index(session: Session, *, projection_id: uuid.UUID) -> int:
    """Give every projected node a dense index, ordered by entity id."""

    with graph_sql_stage("layout_prepare_node_index"):
        session.execute(text(f"DROP TABLE IF EXISTS pg_temp.{_INDEX_TABLE}"))
        session.execute(
            text(
                f"CREATE TEMP TABLE {_INDEX_TABLE} ON COMMIT DROP AS "
                "SELECT entity_id, "
                "(row_number() OVER (ORDER BY entity_id))::int - 1 AS idx "
                "FROM network_graph_projection_nodes WHERE projection_id = :projection_id"
            ),
            {"projection_id": projection_id},
        )
        session.execute(text(f"CREATE UNIQUE INDEX ON {_INDEX_TABLE} (entity_id)"))
        session.execute(text(f"CREATE UNIQUE INDEX ON {_INDEX_TABLE} (idx)"))
        session.execute(text(f"ANALYZE {_INDEX_TABLE}"))
        return int(session.execute(text(f"SELECT count(*) FROM {_INDEX_TABLE}")).scalar_one())


def read_layout_edges(session: Session, *, projection_id: uuid.UUID) -> np.ndarray:
    """Stream the edge list back as an ``(m, 2)`` int32 array of node indices."""

    blocks: list[np.ndarray] = []
    with graph_sql_stage("layout_edge_read"):
        # ``stream_results`` on the session's already-open connection is
        # silently ignored, which would buffer every row as Row objects before
        # the first one reached numpy. ``stream_full_read`` puts it on the
        # statement -- and plans for the whole result, which is what the edge
        # read is: a cursor planned for its first rows picks nested loops over
        # two joins against the node index and never finishes.
        result = stream_full_read(
            session,
            _EDGE_SQL,
            {"projection_id": projection_id},
            chunk=_LAYOUT_EDGE_READ_CHUNK_ROWS,
        )
        try:
            while True:
                started = perf_counter()
                try:
                    partition = result.fetchmany(_LAYOUT_EDGE_READ_CHUNK_ROWS)
                finally:
                    record_graph_fetch_wait(perf_counter() - started)
                if not partition:
                    break
                blocks.append(np.asarray(partition, dtype=np.int32).reshape(len(partition), 2))
        finally:
            result.close()
    if not blocks:
        return np.zeros((0, 2), dtype=np.int32)
    if len(blocks) == 1:
        return blocks[0]
    return np.concatenate(blocks, axis=0)


def write_layout_positions(
    session: Session,
    *,
    projection_id: uuid.UUID,
    positions: np.ndarray,
) -> int:
    """Write coordinates back in set-based chunks, in dense index order.

    Chunked rather than one statement: a single UPDATE of a million rows on a
    2 vCPU PostgreSQL is exactly the shape the per-statement cap exists to
    catch, and each chunk republishes the stage so a stuck write is visible.
    """

    updated = 0
    total = int(positions.shape[0])
    for first_index in range(0, total, _LAYOUT_WRITE_CHUNK_ROWS):
        stop = min(first_index + _LAYOUT_WRITE_CHUNK_ROWS, total)
        chunk = positions[first_index:stop]
        with graph_sql_stage("layout_coordinate_write"):
            result = session.execute(
                _WRITE_SQL,
                {
                    "projection_id": projection_id,
                    "first_index": first_index,
                    "xs": [float(value) for value in chunk[:, 0]],
                    "ys": [float(value) for value in chunk[:, 1]],
                },
            )
        updated += int(cast(CursorResult[Any], result).rowcount or 0)
    return updated


__all__ = [
    "prepare_layout_node_index",
    "read_layout_edges",
    "write_layout_positions",
]
