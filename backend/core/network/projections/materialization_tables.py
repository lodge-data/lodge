"""Post-commit table maintenance for persisted network graph projections."""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from backend.core.db.owner_operations import analyze_table

logger = logging.getLogger(__name__)

PROJECTION_ROW_TABLES = (
    "network_graph_projection_nodes",
    "network_graph_projection_edges",
)
_COMMITTED_PROJECTION_ANALYZE_MIN_ROWS = 50_000
_COMMITTED_PROJECTION_ANALYZE_LOCK_TIMEOUT_MS = 100
# ANALYZE samples 300 * default_statistics_target (30,000) rows from random
# pages, so on a cold multi-million-row table it costs tens of thousands of
# random reads. At 2,000 ms a large edges table never finishes, which
# leaves its planner stats to autoanalyze alone. The small lock_timeout
# above is what keeps this off writers' backs; the statement bound only has
# to be generous enough for the sample to land.
_COMMITTED_PROJECTION_ANALYZE_STATEMENT_TIMEOUT_MS = 30_000
_ORPHAN_ROW_PRUNE_LOCK_TIMEOUT_MS = 100
_ORPHAN_ROW_PRUNE_STATEMENT_TIMEOUT_MS = 2_000
_ORPHAN_ROW_PRUNE_ROW_LIMIT = 25_000

_ORPHAN_PRUNE_STATEMENTS = {
    "network_graph_projection_nodes": text(
        """
        WITH orphan_rows AS (
            SELECT child.ctid
            FROM network_graph_projection_nodes child
            WHERE NOT EXISTS (
                SELECT 1
                FROM network_graph_projections projection
                WHERE projection.id = child.projection_id
            )
            LIMIT :max_rows_per_table
        )
        DELETE FROM network_graph_projection_nodes child
        USING orphan_rows orphan
        WHERE child.ctid = orphan.ctid
        """
    ),
    "network_graph_projection_edges": text(
        """
        WITH orphan_rows AS (
            SELECT child.ctid
            FROM network_graph_projection_edges child
            WHERE NOT EXISTS (
                SELECT 1
                FROM network_graph_projections projection
                WHERE projection.id = child.projection_id
            )
            LIMIT :max_rows_per_table
        )
        DELETE FROM network_graph_projection_edges child
        USING orphan_rows orphan
        WHERE child.ctid = orphan.ctid
        """
    ),
}


def _assert_committed_projection_present(
    session: Session,
    *,
    projection_id: uuid.UUID,
    expected_node_count: int,
    expected_edge_count: int,
    phase: str,
) -> None:
    row = session.execute(
        text(
            """
            SELECT
                EXISTS (
                    SELECT 1
                    FROM network_graph_projections
                    WHERE id = :projection_id
                ) AS projection_exists,
                (
                    SELECT count(*)
                    FROM network_graph_projection_nodes
                    WHERE projection_id = :projection_id
                ) AS node_rows,
                (
                    SELECT count(*)
                    FROM network_graph_projection_edges
                    WHERE projection_id = :projection_id
                ) AS edge_rows
            """
        ),
        {"projection_id": projection_id},
    ).one()
    projection_exists, node_rows, edge_rows = row
    if not projection_exists:
        raise RuntimeError(f"network graph projection disappeared after {phase}")
    actual_nodes = int(node_rows or 0)
    actual_edges = int(edge_rows or 0)
    if actual_nodes != expected_node_count:
        raise RuntimeError(
            f"network graph projection node row count mismatch after {phase}: "
            f"expected {expected_node_count}, got {actual_nodes}"
        )
    if actual_edges != expected_edge_count:
        raise RuntimeError(
            f"network graph projection edge row count mismatch after {phase}: "
            f"expected {expected_edge_count}, got {actual_edges}"
        )


def maintain_committed_network_graph_projection_tables(
    session: Session,
    *,
    projection_id: uuid.UUID | None = None,
    projected_rows: int | None = None,
    analyze_min_projected_rows: int = _COMMITTED_PROJECTION_ANALYZE_MIN_ROWS,
) -> bool:
    """Refresh planner stats after committed projection replacement.

    Projection recompute is project-scoped, but the projection row tables are
    global. A synchronous table-wide VACUUM after every project refresh becomes
    global work in the hot path as the installation grows. Autovacuum owns dead
    tuple cleanup; this path only refreshes planner stats when the changed
    projection is large enough to matter.
    """

    if not _should_analyze_committed_projection_tables(
        session,
        projection_id=projection_id,
        projected_rows=projected_rows,
        analyze_min_projected_rows=analyze_min_projected_rows,
    ):
        return False
    bind = session.get_bind()
    engine = bind if isinstance(bind, Engine) else bind.engine
    analyzed: list[str] = []
    try:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(
                text(f"SET lock_timeout = '{_COMMITTED_PROJECTION_ANALYZE_LOCK_TIMEOUT_MS}ms'")
            )
            connection.execute(
                text(
                    "SET statement_timeout = "
                    f"'{_COMMITTED_PROJECTION_ANALYZE_STATEMENT_TIMEOUT_MS}ms'"
                )
            )
            for table_name in PROJECTION_ROW_TABLES:
                # One attempt per table: they differ in size, and a table that
                # exhausts the bound must not cancel the table after it.
                try:
                    analyze_table(connection, table_name)
                except SQLAlchemyError:
                    logger.info(
                        "Skipped post-commit analyze for %s under load",
                        table_name,
                        exc_info=True,
                    )
                else:
                    analyzed.append(table_name)
    except SQLAlchemyError:
        logger.info(
            "Skipped post-commit network projection table analyze under load",
            exc_info=True,
        )
        return False
    return len(analyzed) == len(PROJECTION_ROW_TABLES)


def prune_orphaned_network_graph_projection_rows(
    session: Session,
    *,
    max_rows_per_table: int = _ORPHAN_ROW_PRUNE_ROW_LIMIT,
) -> dict[str, int]:
    """Opportunistically delete child rows left by failed projection commits."""

    bind = session.get_bind()
    try:
        if isinstance(bind, Connection):
            return _prune_orphaned_projection_rows_on_connection(
                bind,
                max_rows_per_table=max_rows_per_table,
                local_settings=True,
            )
        engine = bind if isinstance(bind, Engine) else bind.engine
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            return _prune_orphaned_projection_rows_on_connection(
                connection,
                max_rows_per_table=max_rows_per_table,
                local_settings=False,
            )
    except SQLAlchemyError:
        logger.info(
            "Skipped orphan network projection row prune under load",
            exc_info=True,
        )
        return {}


def _prune_orphaned_projection_rows_on_connection(
    connection: Connection, *, max_rows_per_table: int, local_settings: bool
) -> dict[str, int]:
    settings_scope = "LOCAL " if local_settings else ""
    connection.execute(
        text(f"SET {settings_scope}lock_timeout = '{_ORPHAN_ROW_PRUNE_LOCK_TIMEOUT_MS}ms'")
    )
    connection.execute(
        text(
            f"SET {settings_scope}statement_timeout = '{_ORPHAN_ROW_PRUNE_STATEMENT_TIMEOUT_MS}ms'"
        )
    )
    deleted: dict[str, int] = {}
    for table_name in PROJECTION_ROW_TABLES:
        result = connection.execute(
            _ORPHAN_PRUNE_STATEMENTS[table_name],
            {"max_rows_per_table": max_rows_per_table},
        )
        deleted[table_name] = int(getattr(result, "rowcount", 0) or 0)
    return {table_name: count for table_name, count in deleted.items() if count > 0}


def _should_analyze_committed_projection_tables(
    session: Session,
    *,
    projection_id: uuid.UUID | None,
    projected_rows: int | None,
    analyze_min_projected_rows: int,
) -> bool:
    if analyze_min_projected_rows <= 0:
        return True
    if projected_rows is not None:
        return projected_rows >= analyze_min_projected_rows
    if projection_id is None:
        return True
    projected_rows = int(
        session.execute(
            text(
                """
                SELECT
                    (
                        SELECT count(*)::bigint
                        FROM network_graph_projection_nodes
                        WHERE projection_id = :projection_id
                    )
                    +
                    (
                        SELECT count(*)::bigint
                        FROM network_graph_projection_edges
                        WHERE projection_id = :projection_id
                    )
                """
            ),
            {"projection_id": projection_id},
        ).scalar_one()
        or 0
    )
    return projected_rows >= analyze_min_projected_rows


__all__ = [
    "PROJECTION_ROW_TABLES",
    "_assert_committed_projection_present",
    "_prune_orphaned_projection_rows_on_connection",
    "_should_analyze_committed_projection_tables",
    "maintain_committed_network_graph_projection_tables",
    "prune_orphaned_network_graph_projection_rows",
]
