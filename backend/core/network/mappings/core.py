"""Shared helpers for building graph + facet responses from a NetworkMapping.

The HTTP endpoint in :mod:`backend.api.network.mapping` and the
publish-snapshot adapter in :mod:`backend.core.publishing.network` both
need to materialise a mapping into ``{nodes, edges, stats}`` and a facet
catalog. The SQL assembly used to live only in the HTTP layer; this
module is the single home for it now.

Security invariants mirror the HTTP layer's:

- Column names never come from a request body. They come from a stored
  ``NetworkMapping`` row (validated at write time) and are re-checked
  against :data:`backend.core.security.sql_safety.PG_IDENT_RE` before being
  interpolated into SQL text as quoted identifiers.
- Filter values flow through SQLAlchemy text bindings, not string
  interpolation.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import Any, Optional

from sqlmodel import Session

from backend.core.security.sql_safety import PG_IDENT_RE, is_valid_data_table_name
from backend.core.tables.duckdb import (
    named_to_positional_binds,
    query_multi_table,
)
from backend.core.tables.ingestion.core import MAX_ROWS
from backend.models.tables.data_tables import DataTable
from backend.models.workspaces.network_mappings import NetworkMapping

logger = logging.getLogger(__name__)

FACET_VALUE_CAP = 200

#: Runs one SQL statement against a mapping table and returns its rows. The
#: default reads the table as the caller sees it; a publication passes a runner
#: over the rows and columns the publisher may export.
QueryRunner = Callable[[DataTable, str, dict[str, Any]], list[dict[str, Any]]]


class MappingConfigError(ValueError):
    """Raised when a stored mapping references missing/unsafe data."""


class FilterValidationError(ValueError):
    """Raised when a caller-supplied filter is malformed for a mapping."""


def column_names(dt: DataTable) -> set[str]:
    """Return the set of validated column names on a DataTable."""
    return {str(c["name"]) for c in (dt.columns or []) if isinstance(c, dict) and c.get("name")}


def load_datatable(
    session: Session,
    table_id: uuid.UUID,
    project_id: uuid.UUID,
    label: str,
) -> DataTable:
    """Return a DataTable that belongs to *project_id*.

    Raises :class:`MappingConfigError` on missing row, cross-project
    reference, or an unsafe ``pg_table_name`` (defence-in-depth).
    """
    dt = session.get(DataTable, table_id)
    if dt is None or dt.project_id != project_id:
        raise MappingConfigError(f"{label} not found in project")
    if not is_valid_data_table_name(dt.pg_table_name):
        raise MappingConfigError(f"{label} has unsafe pg_table_name")
    return dt


def ensure_safe_mapping_cols(mapping: NetworkMapping) -> None:
    """Re-check every stored column name before interpolating into SQL."""
    required = (
        mapping.node_id_col,
        mapping.edge_source_col,
        mapping.edge_target_col,
    )
    optional = (
        mapping.node_label_col,
        mapping.edge_weight_col,
        mapping.color_by_col,
        mapping.size_by_col,
        mapping.shape_by_col,
    )
    for col_name in required:
        if not PG_IDENT_RE.fullmatch(col_name):
            raise MappingConfigError("Stored mapping has unsafe column")
    for optional_col in optional:
        if optional_col is not None and not PG_IDENT_RE.fullmatch(optional_col):
            raise MappingConfigError("Stored mapping has unsafe column")


def resolve_tables(session: Session, mapping: NetworkMapping) -> tuple[DataTable, DataTable]:
    """Return ``(node_dt, edge_dt)`` for a mapping.

    When ``edge_table_id`` is null, the node table doubles as the edge
    table.
    """
    node_dt = load_datatable(session, mapping.node_table_id, mapping.project_id, "node_table_id")
    edge_dt = (
        load_datatable(session, mapping.edge_table_id, mapping.project_id, "edge_table_id")
        if mapping.edge_table_id is not None
        else node_dt
    )
    return node_dt, edge_dt


def _table_for_filter_col(node_dt: DataTable, edge_dt: DataTable, col: str) -> DataTable:
    """Pick the DataTable a filter column lives on (node-first, then edge)."""
    if col in column_names(node_dt):
        return node_dt
    return edge_dt


def _run_engine_query(
    session: Session,
    dt: DataTable,
    sql_with_named_binds: str,
    binds: dict,
) -> list[dict[str, Any]]:
    """Run ``sql_with_named_binds`` with ``binds`` and return rows
    as a list of dicts.

    Runs through DuckDB-on-Parquet via ``query_multi_table``, which
    registers the DataTable under its ``pg_table_name``. The
    named-to-positional translation is done here so callers can keep
    their SQL strings unchanged.
    """
    duckdb_sql, positional = named_to_positional_binds(sql_with_named_binds, binds)
    result = query_multi_table(session, duckdb_sql, [dt], params=positional)
    return result.rows


def read_runner(session: Session) -> QueryRunner:
    """The runner that reads each table as the current caller may read it."""

    def run(dt: DataTable, sql: str, binds: dict[str, Any]) -> list[dict[str, Any]]:
        return _run_engine_query(session, dt, sql, binds)

    return run


def _facet_for_multi(run: QueryRunner, dt: DataTable, col: str) -> dict[str, Any]:
    # ``col`` and ``dt.pg_table_name`` both validated upstream by the
    # allowlist regex. Neither engine can bind identifiers as
    # parameters; values flow through the bind dict.
    sql = (
        f'SELECT DISTINCT "{col}" AS v FROM "{dt.pg_table_name}" '
        f'WHERE "{col}" IS NOT NULL ORDER BY 1 LIMIT :cap'
    )
    rows = run(dt, sql, {"cap": FACET_VALUE_CAP})
    return {"type": "multi", "values": [r["v"] for r in rows]}


def _facet_for_range(run: QueryRunner, dt: DataTable, col: str, kind: str) -> dict[str, Any]:
    sql = f'SELECT MIN("{col}") AS lo, MAX("{col}") AS hi FROM "{dt.pg_table_name}"'
    rows = run(dt, sql, {})
    lo = rows[0]["lo"] if rows else None
    hi = rows[0]["hi"] if rows else None
    if kind == "daterange":
        return {
            "type": "daterange",
            "min": lo.isoformat() if lo is not None and hasattr(lo, "isoformat") else lo,
            "max": hi.isoformat() if hi is not None and hasattr(hi, "isoformat") else hi,
        }
    return {"type": "range", "min": lo, "max": hi}


def build_facets(
    session: Session,
    mapping: NetworkMapping,
    *,
    node_dt: Optional[DataTable] = None,
    edge_dt: Optional[DataTable] = None,
    run: Optional[QueryRunner] = None,
) -> dict[str, dict[str, Any]]:
    """Compute the facet catalog for a mapping's filter list.

    Corrupt filter entries (missing type, unsafe col) are skipped with a
    warning rather than failing the whole request. ``run`` defaults to the
    caller's own read of each table.
    """
    if node_dt is None or edge_dt is None:
        node_dt, edge_dt = resolve_tables(session, mapping)
    run = run or read_runner(session)

    facets: dict[str, dict[str, Any]] = {}
    for spec in mapping.filters or []:
        col = spec.get("col") if isinstance(spec, dict) else None
        kind = spec.get("type") if isinstance(spec, dict) else None
        if not isinstance(col, str) or not PG_IDENT_RE.fullmatch(col):
            logger.warning("Skipping filter with unsafe column: %r", col)
            continue
        dt = _table_for_filter_col(node_dt, edge_dt, col)
        if col not in column_names(dt):
            logger.warning("Skipping filter col %r; not in table", col)
            continue
        if kind == "multi":
            facets[col] = _facet_for_multi(run, dt, col)
        elif kind in ("range", "daterange"):
            facets[col] = _facet_for_range(run, dt, col, kind)
        else:
            logger.warning("Skipping filter %r with unknown type %r", col, kind)

    return facets


def build_filter_clauses(
    requested: dict[str, Any],
    catalog: dict[str, dict],
    node_dt: DataTable,
    edge_dt: DataTable,
) -> tuple[list[str], list[str], dict[str, Any]]:
    """Return ``(node_where_clauses, edge_where_clauses, bind_params)``.

    Every column name is validated against the mapping's filter catalog
    (type + existence), the DataTable's columns (existence), and
    ``PG_IDENT_RE.fullmatch`` (shape). Filter values always flow through
    SQLAlchemy text bindings. Raises :class:`FilterValidationError` on
    any malformed input.
    """
    node_clauses: list[str] = []
    edge_clauses: list[str] = []
    binds: dict[str, Any] = {}
    node_cols = column_names(node_dt)
    edge_cols = column_names(edge_dt)

    for col, value in requested.items():
        if not isinstance(col, str) or not PG_IDENT_RE.fullmatch(col):
            raise FilterValidationError(f"Filter column {col!r} is not a safe identifier")
        spec = catalog.get(col)
        if spec is None:
            raise FilterValidationError(f"Filter column {col!r} not in mapping catalog")
        kind = spec.get("type")
        if col in node_cols:
            bucket = node_clauses
        elif col in edge_cols:
            bucket = edge_clauses
        else:
            raise FilterValidationError(f"Filter column {col!r} missing from its referenced table")

        param_base = f"f_{len(binds)}"
        if kind == "multi":
            values = value if isinstance(value, list) else [value]
            if not values:
                continue
            placeholders: list[str] = []
            for i, v in enumerate(values):
                key = f"{param_base}_{i}"
                binds[key] = v
                placeholders.append(f":{key}")
            bucket.append(f'"{col}" IN ({", ".join(placeholders)})')
        elif kind in ("range", "daterange"):
            if not isinstance(value, dict):
                raise FilterValidationError(f"Filter {col!r} expects {{min, max}} object")
            lo = value.get("min")
            hi = value.get("max")
            if lo is not None:
                key = f"{param_base}_lo"
                binds[key] = lo
                bucket.append(f'"{col}" >= :{key}')
            if hi is not None:
                key = f"{param_base}_hi"
                binds[key] = hi
                bucket.append(f'"{col}" <= :{key}')
        else:
            raise FilterValidationError(f"Unsupported filter type {kind!r} for {col!r}")

    return node_clauses, edge_clauses, binds


def _build_node_sql(node_dt: DataTable, where: list[str]) -> str:
    where_sql = f" WHERE {' AND '.join(where)}" if where else ""
    return f'SELECT * FROM "{node_dt.pg_table_name}"{where_sql} LIMIT {int(MAX_ROWS) + 1}'


def _build_edge_sql(
    edge_dt: DataTable,
    mapping: NetworkMapping,
    node_ids: set[Any],
    edge_where: list[str],
) -> tuple[str, dict[str, Any]]:
    binds: dict[str, Any] = {}
    clauses = list(edge_where)
    if node_ids:
        placeholders: list[str] = []
        for i, nid in enumerate(node_ids):
            key = f"n_{i}"
            binds[key] = nid
            placeholders.append(f":{key}")
        placeholder_sql = ", ".join(placeholders)
        clauses.append(
            f'"{mapping.edge_source_col}" IN ({placeholder_sql}) '
            f'AND "{mapping.edge_target_col}" IN ({placeholder_sql})'
        )
    where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    weight_expr = f', "{mapping.edge_weight_col}" AS _weight' if mapping.edge_weight_col else ""
    sql = (
        f'SELECT "{mapping.edge_source_col}" AS _source, '
        f'"{mapping.edge_target_col}" AS _target'
        f"{weight_expr} "
        f'FROM "{edge_dt.pg_table_name}"{where_sql} '
        f"LIMIT {int(MAX_ROWS) + 1}"
    )
    return sql, binds


def build_graph_from_tables(
    session: Session,
    mapping: NetworkMapping,
    *,
    requested_filters: Optional[dict[str, Any]] = None,
    node_dt: Optional[DataTable] = None,
    edge_dt: Optional[DataTable] = None,
    run: Optional[QueryRunner] = None,
) -> dict[str, Any]:
    """Materialise ``{nodes, edges, stats}`` by reading the underlying tables.

    Both the HTTP ``GET /graph`` endpoint and the publish-snapshot adapter
    route through this function. Same SQL, same truncation rule, same
    shape. ``run`` defaults to the caller's own read of each table.

    Raises :class:`FilterValidationError` for malformed filter input and
    :class:`MappingConfigError` when stored config is unsafe.
    """
    ensure_safe_mapping_cols(mapping)
    if node_dt is None or edge_dt is None:
        node_dt, edge_dt = resolve_tables(session, mapping)
    run = run or read_runner(session)

    catalog = {
        spec["col"]: spec
        for spec in (mapping.filters or [])
        if isinstance(spec, dict) and isinstance(spec.get("col"), str)
    }
    node_clauses, edge_clauses, filter_binds = build_filter_clauses(
        requested_filters or {}, catalog, node_dt, edge_dt
    )

    node_sql = _build_node_sql(node_dt, node_clauses)
    node_row_dicts = run(node_dt, node_sql, filter_binds)
    node_truncated = len(node_row_dicts) > MAX_ROWS
    if node_truncated:
        node_row_dicts = node_row_dicts[:MAX_ROWS]

    id_col = mapping.node_id_col
    label_col = mapping.node_label_col
    nodes: list[dict[str, Any]] = []
    node_ids: set[Any] = set()
    for attrs in node_row_dicts:
        nid = attrs.get(id_col)
        if nid is None:
            continue
        node_ids.add(nid)
        node = {"id": nid, "label": attrs.get(label_col) if label_col else nid}
        node.update(attrs)
        nodes.append(node)

    edge_sql, edge_binds = _build_edge_sql(edge_dt, mapping, node_ids, edge_clauses)
    # Merge filter binds with endpoint binds; namespaces (``f_*`` vs ``n_*``)
    # don't collide by construction.
    edge_params = {**filter_binds, **edge_binds}
    edge_row_dicts = run(edge_dt, edge_sql, edge_params)
    edge_truncated = len(edge_row_dicts) > MAX_ROWS
    if edge_truncated:
        edge_row_dicts = edge_row_dicts[:MAX_ROWS]

    edges: list[dict[str, Any]] = []
    for row in edge_row_dicts:
        source = row.get("_source")
        target = row.get("_target")
        if source is None or target is None:
            continue
        edge: dict[str, Any] = {"source": source, "target": target}
        if mapping.edge_weight_col:
            edge["weight"] = row.get("_weight")
        edges.append(edge)

    return {
        "nodes": nodes,
        "edges": edges,
        "stats": {
            "node_count": len(nodes),
            "edge_count": len(edges),
            "truncated": node_truncated or edge_truncated,
            "row_cap": MAX_ROWS,
        },
    }
