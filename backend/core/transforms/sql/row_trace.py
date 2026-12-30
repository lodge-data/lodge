"""Trace a SQL transform run's output rows back to the input rows they came from."""

from __future__ import annotations

import dataclasses
import logging
import uuid
from typing import TYPE_CHECKING, Any

from sqlmodel import Session

from backend.core.tables.ingestion.column_schema import INTERNAL_ROW_ID_COLUMN
from backend.core.transforms.lineage.row_sources import encode_row_sources, untraced_row_sources
from backend.core.transforms.sql.inputs import _sql_input_alias
from backend.core.transforms.sql.row_sources import (
    MATCH_BATCH_ROWS,
    MAX_TRACED_ROWS,
    RowSourcesUnsupported,
    TracedInput,
    match_row_sources,
    rewrite_with_row_sources,
)
from backend.models.transforms import Transform

if TYPE_CHECKING:
    from backend.core.transforms.incremental import IncrementalInputs
    from backend.core.transforms.sql.executor import SqlTransformPlan

logger = logging.getLogger(__name__)


def _traced_inputs(
    plan: SqlTransformPlan,
) -> tuple[SqlTransformPlan, dict[str, TracedInput], dict[int, uuid.UUID]]:
    """The plan the trace runs, each table name it reads, and each trace index's table.

    An input read with a column selection gets ``__row_id`` added to the
    selection for the trace run only; the query still sees just its columns.
    """
    traced: dict[str, TracedInput] = {}
    tables: dict[int, uuid.UUID] = {}
    referenced = []
    for index, entry in enumerate(plan.referenced_inputs):
        alias = _sql_input_alias(entry)
        table = entry.datatable
        if alias is None or table is None:
            referenced.append(entry)
            if alias is not None:
                # A staged frame, not a table: its rows have no identity to name.
                traced[alias] = TracedInput(index, False)
            continue
        names = [str(column["name"]) for column in table.columns or []]
        has_row_ids = INTERNAL_ROW_ID_COLUMN in names
        added = False
        selected = entry.source_entry.get("columns")
        if isinstance(selected, list):
            wanted = {str(name).casefold() for name in selected}
            names = [name for name in names if name.casefold() in wanted]
            if has_row_ids and INTERNAL_ROW_ID_COLUMN.casefold() not in wanted:
                added = True
                columns = [*selected, INTERNAL_ROW_ID_COLUMN]
                entry = dataclasses.replace(
                    entry, source_entry={**entry.source_entry, "columns": columns}
                )
        referenced.append(entry)
        traced[alias] = TracedInput(index, has_row_ids, tuple(names), added)
        tables[index] = table.id
    for index, dt in enumerate(plan.referenced_dts, start=len(plan.referenced_inputs)):
        names = [str(column["name"]) for column in dt.columns or []]
        traced[dt.pg_table_name] = TracedInput(index, INTERNAL_ROW_ID_COLUMN in names, tuple(names))
        tables[index] = dt.id
    return dataclasses.replace(plan, referenced_inputs=referenced), traced, tables


def trace_sql_rows(
    session: Session,
    transform: Transform,
    plan: SqlTransformPlan,
    result: Any,
    input_transaction_ids: dict[uuid.UUID, uuid.UUID | None],
    *,
    incremental: IncrementalInputs | None = None,
) -> list[str]:
    """One stored ``__lodge_row_sources`` value per row of ``result``, in order.

    The query runs a second time with tracing, over the same pinned input
    snapshots (and, for an incremental run, the same window of new rows).
    Whenever tracing is not possible every row says why.
    """
    from backend.core.transforms.sql.executor import query_sql_plan

    rows = result.num_rows
    if rows > MAX_TRACED_ROWS:
        return [untraced_row_sources("too_many_rows")] * rows
    try:
        import duckdb

        traced_plan, inputs, tables = _traced_inputs(plan)
        with duckdb.connect() as conn:
            rewritten = rewrite_with_row_sources(conn, plan.select_sql, inputs)
        traced = query_sql_plan(
            session,
            transform,
            dataclasses.replace(traced_plan, select_sql=rewritten),
            incremental=incremental,
        )
        if traced is None:
            raise RowSourcesUnsupported("postgres_input")
        traced_result, traced_snapshots = traced
        if traced_snapshots != input_transaction_ids:
            raise RowSourcesUnsupported("input_changed")
        matched = match_row_sources(result, traced_result)

        def resolve(ref: str) -> tuple[uuid.UUID, uuid.UUID | None, str]:
            index, _, row_id = ref.partition(":")
            table_id = tables[int(index)]
            return table_id, input_transaction_ids.get(table_id), row_id

        return [
            encode_row_sources(resolve(ref) for ref in refs or ())
            for start in range(0, len(matched), MATCH_BATCH_ROWS)
            for refs in matched.slice(start, MATCH_BATCH_ROWS).to_pylist()
        ]
    except RowSourcesUnsupported as exc:
        logger.info("SQL transform %s rows untraced: %s", transform.id, exc.reason)
        return [untraced_row_sources(exc.reason)] * rows
    except Exception:  # noqa: BLE001 - tracing never fails the run it describes
        logger.exception("SQL transform %s row tracing failed", transform.id)
        return [untraced_row_sources("trace_failed")] * rows


__all__ = ["trace_sql_rows"]
