"""Storage footprint diagnostics for ontology scale harnesses."""

from __future__ import annotations

from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.db.owner_operations import analyze_table, maintenance_connection
from backend.modules.ontology.e2e_scale.storage.health import (
    storage_health_finding_tables,
    storage_health_findings,
)
from backend.modules.ontology.e2e_scale.storage.maintenance_plan import (
    storage_maintenance_plan,
)
from backend.modules.ontology.e2e_scale.storage.tables import (
    AUDIT_HOT_TABLES,
    STORAGE_FOOTPRINT_TABLES,
)
from backend.modules.ontology.resolution.maintenance.candidate_retention import (
    stale_resolution_candidate_summary,
)

__all__ = [
    "AUDIT_HOT_TABLES",
    "STORAGE_FOOTPRINT_TABLES",
    "storage_health_finding_tables",
    "storage_health_findings",
]


def storage_footprint(session: Session) -> dict[str, Any]:
    database_bytes = int(
        session.execute(text("SELECT pg_database_size(current_database())::bigint")).scalar_one()
        or 0
    )
    table_size_stmt = _table_storage_statement(limit=None)
    top_tables_stmt = _table_storage_statement(limit=15)
    table_rows = {
        str(row.relname): _table_storage_row_payload(row)
        for row in session.execute(
            table_size_stmt,
            {"table_names": STORAGE_FOOTPRINT_TABLES},
        )
    }
    table_counts = {table_name: _table_row_count(session, table_name) for table_name in table_rows}
    tables = {
        table_name: _table_footprint_payload(storage, table_counts.get(table_name, 0))
        for table_name, storage in table_rows.items()
    }
    payload = {
        "database_bytes": database_bytes,
        "database_mib": _bytes_to_mib(database_bytes),
        "tables": tables,
        "top_tables": [
            {
                "table": str(row.relname),
                **_table_footprint_payload(
                    _table_storage_row_payload(row),
                    table_counts.get(str(row.relname), 0),
                ),
            }
            for row in session.execute(
                top_tables_stmt,
                {"table_names": STORAGE_FOOTPRINT_TABLES},
            )
        ],
        "top_indexes": _top_index_footprints(session, limit=25),
        "candidate_retention": stale_resolution_candidate_summary(session),
    }
    health_findings = storage_health_findings(payload)
    payload["health_findings"] = health_findings
    payload["maintenance_plan"] = storage_maintenance_plan(
        health_findings=health_findings,
    )
    return payload


def vacuum_analyze_storage_footprint_tables(
    session: Session,
    *,
    table_names: tuple[str, ...] = STORAGE_FOOTPRINT_TABLES,
) -> None:
    """Refresh storage stats after a committed scale run.

    Revision activation retires canonical read-model rows with regular UPDATEs.
    PostgreSQL correctly exposes those old row versions as dead tuples until
    vacuum runs; storage gates should measure the post-maintenance steady state,
    not the brief MVCC state immediately after a large committed revision.
    """

    unsupported = set(table_names) - set(STORAGE_FOOTPRINT_TABLES)
    if unsupported:
        raise ValueError(
            "unsupported storage maintenance table(s): "
            + ", ".join(sorted(unsupported))
        )
    if not isinstance(session.get_bind(), Engine):
        session.commit()
        return
    session.commit()
    # VACUUM needs the table owner and an autocommit connection.
    with maintenance_connection() as connection:
        for table_name in table_names:
            connection.execute(text(f"VACUUM (ANALYZE) {table_name}"))


def analyze_storage_footprint_tables(
    session: Session,
    *,
    table_names: tuple[str, ...] = STORAGE_FOOTPRINT_TABLES,
) -> None:
    """Refresh planner statistics without vacuuming large shared tables."""

    unsupported = set(table_names) - set(STORAGE_FOOTPRINT_TABLES)
    if unsupported:
        raise ValueError(
            "unsupported storage statistics table(s): "
            + ", ".join(sorted(unsupported))
        )
    if not isinstance(session.get_bind(), Engine):
        session.commit()
        return
    session.commit()
    # One table per transaction keeps each ANALYZE's lock short.
    for table_name in table_names:
        analyze_table(session, table_name)
        session.commit()


def rewrite_storage_footprint_tables(
    session: Session,
    *,
    table_names: tuple[str, ...],
) -> None:
    """Physically rewrite selected ontology scale tables after large prunes.

    Regular VACUUM refreshes planner statistics and clears dead tuples, but it
    does not compact a table's heap file. Use this explicit maintenance path
    only for operator-selected tables because VACUUM FULL takes an exclusive
    table lock while rewriting the relation.
    """

    unsupported = set(table_names) - set(STORAGE_FOOTPRINT_TABLES)
    if unsupported:
        raise ValueError(
            "unsupported storage rewrite table(s): "
            + ", ".join(sorted(unsupported))
        )
    if not table_names:
        return
    session.commit()
    # VACUUM FULL needs the table owner and an autocommit connection.
    with maintenance_connection() as connection:
        for table_name in table_names:
            connection.execute(text(f"VACUUM (FULL, ANALYZE) {table_name}"))


def reindex_storage_footprint_tables(
    session: Session,
    *,
    table_names: tuple[str, ...] = STORAGE_FOOTPRINT_TABLES,
    concurrently: bool = True,
) -> None:
    """Rebuild indexes for ontology scale tables after high-churn runs."""

    unsupported = set(table_names) - set(STORAGE_FOOTPRINT_TABLES)
    if unsupported:
        raise ValueError(
            "unsupported storage maintenance table(s): "
            + ", ".join(sorted(unsupported))
        )
    session.commit()
    mode = " CONCURRENTLY" if concurrently else ""
    # REINDEX needs the table owner; CONCURRENTLY also needs autocommit.
    with maintenance_connection() as connection:
        for table_name in table_names:
            connection.execute(text(f"REINDEX TABLE{mode} {table_name}"))


def _table_storage_statement(*, limit: int | None):
    limit_clause = "LIMIT :limit" if limit is not None else ""
    statement = text(
        f"""
        SELECT
            c.relname,
            pg_total_relation_size(c.oid)::bigint AS bytes,
            pg_relation_size(c.oid)::bigint AS heap_bytes,
            pg_indexes_size(c.oid)::bigint AS index_bytes,
            CASE
                WHEN c.reltoastrelid = 0 THEN 0
                ELSE pg_total_relation_size(c.reltoastrelid)::bigint
            END AS toast_bytes,
            coalesce(s.n_live_tup, 0)::bigint AS estimated_live_rows,
            coalesce(s.n_dead_tup, 0)::bigint AS estimated_dead_rows
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        LEFT JOIN pg_stat_user_tables s ON s.relid = c.oid
        WHERE c.relkind IN ('r', 'm')
          AND n.nspname = 'public'
          AND c.relname IN :table_names
        ORDER BY pg_total_relation_size(c.oid) DESC, c.relname ASC
        {limit_clause}
        """
    ).bindparams(bindparam("table_names", expanding=True))
    if limit is not None:
        statement = statement.bindparams(bindparam("limit", value=limit))
    return statement


def _table_row_count(session: Session, table_name: str) -> int:
    if table_name not in STORAGE_FOOTPRINT_TABLES:
        raise ValueError(f"unsupported storage footprint table: {table_name!r}")
    row = session.execute(text(f"SELECT count(*)::bigint FROM {table_name}")).one()
    return int(row[0] or 0)


def _table_storage_row_payload(row: Any) -> dict[str, int]:
    return {
        "bytes": int(row.bytes or 0),
        "heap_bytes": int(row.heap_bytes or 0),
        "index_bytes": int(row.index_bytes or 0),
        "toast_bytes": int(row.toast_bytes or 0),
        "estimated_live_rows": int(row.estimated_live_rows or 0),
        "estimated_dead_rows": int(row.estimated_dead_rows or 0),
    }


def _table_footprint_payload(storage: dict[str, int], row_count: int) -> dict[str, Any]:
    bytes_value = storage["bytes"]
    heap_bytes = storage["heap_bytes"]
    index_bytes = storage["index_bytes"]
    toast_bytes = storage["toast_bytes"]
    estimated_live_rows = storage["estimated_live_rows"]
    estimated_dead_rows = storage["estimated_dead_rows"]
    estimated_total_rows = estimated_live_rows + estimated_dead_rows
    return {
        "bytes": bytes_value,
        "mib": _bytes_to_mib(bytes_value),
        "heap_bytes": heap_bytes,
        "heap_mib": _bytes_to_mib(heap_bytes),
        "index_bytes": index_bytes,
        "index_mib": _bytes_to_mib(index_bytes),
        "toast_bytes": toast_bytes,
        "toast_mib": _bytes_to_mib(toast_bytes),
        "row_count": row_count,
        "bytes_per_row": round(bytes_value / row_count, 3) if row_count else None,
        "heap_bytes_per_row": round(heap_bytes / row_count, 3) if row_count else None,
        "index_bytes_per_row": round(index_bytes / row_count, 3) if row_count else None,
        "toast_bytes_per_row": round(toast_bytes / row_count, 3) if row_count else None,
        "index_to_heap_ratio": round(index_bytes / heap_bytes, 6) if heap_bytes else None,
        "estimated_live_rows": estimated_live_rows,
        "estimated_dead_rows": estimated_dead_rows,
        "estimated_dead_row_ratio": (
            round(estimated_dead_rows / estimated_total_rows, 6)
            if estimated_total_rows
            else None
        ),
        "estimated_dead_rows_per_live_row": (
            round(estimated_dead_rows / estimated_live_rows, 6)
            if estimated_live_rows
            else None
        ),
    }


def _top_index_footprints(session: Session, *, limit: int) -> list[dict[str, Any]]:
    statement = text(
        """
        SELECT
            table_class.relname AS table_name,
            index_class.relname AS index_name,
            pg_relation_size(index_class.oid)::bigint AS bytes
        FROM pg_index index_def
        JOIN pg_class table_class ON table_class.oid = index_def.indrelid
        JOIN pg_class index_class ON index_class.oid = index_def.indexrelid
        JOIN pg_namespace namespace ON namespace.oid = table_class.relnamespace
        WHERE namespace.nspname = 'public'
          AND table_class.relname IN :table_names
        ORDER BY pg_relation_size(index_class.oid) DESC,
                 table_class.relname ASC,
                 index_class.relname ASC
        LIMIT :limit
        """
    ).bindparams(bindparam("table_names", expanding=True))
    return [
        {
            "table": str(row.table_name),
            "index": str(row.index_name),
            "bytes": int(row.bytes or 0),
            "mib": _bytes_to_mib(int(row.bytes or 0)),
        }
        for row in session.execute(
            statement,
            {"table_names": STORAGE_FOOTPRINT_TABLES, "limit": limit},
        )
    ]


def _bytes_to_mib(value: int) -> float:
    return round(value / 1_048_576, 3)
