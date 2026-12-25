"""Build the packed time-series cache for a mapping's refs.

One routine serves both callers -- the backfill for already-materialized
tables, and materialization itself once it has written its refs -- because the
work is identical: read the source columns those refs point at, group the rows
by identity, and write one packed row per ref.

The grouping is a single ``lexsort`` on (identity, timestamp) whose permutation
is reused for every value column. That matters: every property of an entity
shares one row ordering, so sorting per property does the same sort up to N
times. Letting DuckDB do it as ``list(value ORDER BY ts)`` per property took
30.4 s for 20 properties and ran out of memory at 12.4 GiB for 21; one lexsort
and vectorised gathers is 0.8 s for 121.

Per-value-column reads go through ``ChunkGather`` (``cache_source.py``)
instead of ``ChunkedArray.combine_chunks()``. This function runs once per
bounded page of refs, and ``combine_chunks()`` is an O(total source rows)
copy every time it runs -- paging a 142k-source mapping 128 sources at a time
turned that per-page cost into a total cost that scaled with
pages x source rows instead of pages x page rows. ``ChunkGather`` costs only
what each ref's own series is long.
"""

from __future__ import annotations

import io
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, or_
from sqlmodel import Session, col

from backend.core.io.postgres_copy import copy_buffer_into
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTimeSeriesCache,
    EntityTimeSeriesPropertyRef,
)
from backend.modules.ontology.timeseries.cache_source import ChunkGather

#: Bound the COPY buffer independently of the total number of series.
_COPY_BATCH_ROWS = 1_000
_COPY_BATCH_CHARACTERS = 8 * 1024 * 1024

_VALUE_COLUMN = {
    "number": "value_number",
    "string": "value_string",
    "boolean": "value_boolean",
    "datetime": "value_datetime",
}
_COPY_COLUMNS = (
    "id",
    "tenant_id",
    "created_at",
    "updated_at",
    "ref_id",
    "entity_id",
    "mapping_id",
    "property_name",
    "value_type",
    "observed_at",
    "value_number",
    "value_string",
    "value_boolean",
    "value_datetime",
    "source_transaction_id",
    "source_ref_id",
    "definition_fingerprint",
)
_NULL = r"\N"

#: COPY text format delimits fields with tabs and rows with newlines, so any
#: of these inside a value would end the field or the row early. A source cell
#: holding a tab is enough to shift every later column of that row by one.
_COPY_ESCAPES = (
    ("\\", "\\\\"),
    ("\t", "\\t"),
    ("\n", "\\n"),
    ("\r", "\\r"),
)


def _copy_escape(field: str) -> str:
    """Escape a rendered field for COPY text format.

    Applied to the finished field, after any array-literal quoting, so the
    backslashes that quoting introduced are themselves escaped and survive
    COPY's own unescaping intact.
    """
    for raw, escaped in _COPY_ESCAPES:
        field = field.replace(raw, escaped)
    return field


@dataclass(frozen=True)
class CacheBuildResult:
    rows_written: int
    observations: int
    refs_without_rows: int
    refs_checked: int = 0
    refs_reused: int = 0
    source_transaction_id: uuid.UUID | None = None
    matrix_rows_written: int = 0
    matrix_rows_checked: int = 0
    matrix_rows_reused: int = 0

    def require_complete(self) -> None:
        if self.rows_written + self.refs_reused != self.refs_checked:
            raise ValueError("Time-series cache build left uncached property references")
        if self.matrix_rows_written + self.matrix_rows_reused != self.matrix_rows_checked:
            raise ValueError("Time-series cache build left uncached source matrices")


def _identity_value(ref: EntityTimeSeriesPropertyRef) -> tuple[Any, ...]:
    """The identity tuple a ref selects, in a stable column order."""
    from backend.modules.ontology.timeseries.cache_source import identity_cell

    identity = ref.identity_filter or {}
    return tuple(identity_cell(identity[key]) for key in sorted(identity))


def _array_literal(rendered: Iterable[str]) -> str:
    return "{" + ",".join(rendered) + "}"


def _render_number(values: Sequence[Any]) -> str:
    out = []
    for value in values:
        try:
            number = float(value)
        except (TypeError, ValueError):
            out.append("NULL")
            continue
        # NaN is how a missing numeric cell arrives from Arrow; it is absence,
        # not a value, and Postgres has no float8 NaN literal in an array.
        out.append("NULL" if number != number else repr(number))
    return _array_literal(out)


def _render_quoted(values: Sequence[Any]) -> str:
    out = []
    for value in values:
        if value is None or (isinstance(value, float) and value != value):
            out.append("NULL")
            continue
        text_value = str(value).replace("\\", "\\\\").replace('"', '\\"')
        out.append(f'"{text_value}"')
    return _array_literal(out)


def _render_boolean(values: Sequence[Any]) -> str:
    out = []
    for value in values:
        if value is None or (isinstance(value, float) and value != value):
            out.append("NULL")
        else:
            out.append("t" if bool(value) else "f")
    return _array_literal(out)


def _render_values(values: Sequence[Any], value_type: str) -> dict[str, str]:
    """Render the four value columns; exactly one is populated."""
    cells = dict.fromkeys(_VALUE_COLUMN.values(), _NULL)
    column = _VALUE_COLUMN.get(value_type, "value_string")
    if value_type == "number":
        cells[column] = _render_number(values)
    elif value_type == "boolean":
        cells[column] = _render_boolean(values)
    else:
        cells[column] = _render_quoted(values)
    return cells


def rebuild_cache_for_refs(
    session: Session,
    *,
    datatable: DataTable,
    refs: Sequence[EntityTimeSeriesPropertyRef],
    tenant_id: uuid.UUID | None,
    now: Any,
    table: Any | None = None,
    prepared: Any | None = None,
) -> CacheBuildResult:
    """Replace the cached series for ``refs``, all of which read ``datatable``.

    Every ref here must share a timestamp column and identity columns -- that
    is what lets one scan and one sort answer all of them.

    ``table`` supplies an already-read Arrow table so a mapping-wide rebuild
    scans the source once instead of once per property.
    """

    from backend.core.tables.duckdb.storage import read_datatable_arrow

    if not refs:
        return CacheBuildResult(0, 0, 0)
    first = refs[0]
    timestamp_column = first.timestamp_column
    identity_columns = sorted((first.identity_filter or {}).keys())
    value_columns = list(dict.fromkeys(ref.value_column for ref in refs))
    needed = list(dict.fromkeys([timestamp_column, *identity_columns, *value_columns]))

    if table is None:
        table = read_datatable_arrow(session, datatable, columns=needed)
    present = set(table.schema.names)
    lowered = {name.casefold(): name for name in present}

    def column_of(name: str) -> str | None:
        return name if name in present else lowered.get(name.casefold())

    absent = [name for name in needed if column_of(name) is None]
    if absent:
        raise ValueError(f"Time-series cache source is missing columns: {absent}")

    if prepared is None:
        from backend.modules.ontology.timeseries.cache_source import prepare_series

        prepared = prepare_series(table, datatable, timestamp_column, identity_columns)
    if prepared is None:
        if table.num_rows:
            raise ValueError("Time-series cache source could not be grouped")
        order, starts, ends, group_of_key, timestamp_literals = [], [], [], {}, []
    else:
        order, starts, ends, group_of_key, timestamp_literals = prepared

    refs_by_column: dict[str, list[EntityTimeSeriesPropertyRef]] = {}
    for ref in refs:
        refs_by_column.setdefault(ref.value_column, []).append(ref)

    _delete_cached_rows(session, refs=refs)

    buffer = io.StringIO()
    pending = rows_written = observations = missing = 0
    raw = session.connection().connection.dbapi_connection
    if raw is None:
        # COPY needs the driver connection. A pool that hands back a detached
        # wrapper would otherwise fail deep inside the write loop, after the
        # scan and sort have already been paid for.
        raise RuntimeError("time-series cache build requires a live DBAPI connection")

    def flush() -> None:
        nonlocal buffer, pending
        if not pending:
            return
        buffer.seek(0)
        cursor = raw.cursor()
        try:
            copy_buffer_into(
                cursor,
                table_sql="entity_timeseries_cache",
                column_sql=", ".join(_COPY_COLUMNS),
                buffer=buffer,
            )
        finally:
            cursor.close()
        buffer = io.StringIO()
        pending = 0

    stamp = now.isoformat(sep=" ")
    for value_column, column_refs in refs_by_column.items():
        resolved = column_of(value_column)
        assert resolved is not None  # checked before replacing any cached rows
        # A page's source column can carry hundreds of Arrow IPC chunks.
        # combine_chunks() (or plain ChunkedArray.take()) costs O(total source
        # rows) either way, and this loop runs once per page: paging 100k+
        # sources through it turned a linear scan into a quadratic one. Gather
        # only the rows each ref actually needs, at a cost proportional to
        # that ref's own series length.
        values = ChunkGather(table.column(resolved))
        for ref in column_refs:
            group = group_of_key.get(_identity_value(ref))
            if group is None:
                # A proven empty result is cached too; absence must not cause a
                # full source scan on every request for this transaction.
                start = end = 0
                timestamps = "{}"
                cells = _render_values([], ref.value_type)
                missing += 1
            else:
                start, end = starts[group], ends[group]
                timestamps = timestamp_literals[group]
                cells = _render_values(values.take(order[start:end]), ref.value_type)
            buffer.write(
                "\t".join(
                    (
                        str(ref.id if getattr(ref, "source_ref_id", None) else uuid.uuid4()),
                        _NULL if tenant_id is None else str(tenant_id),
                        stamp,
                        stamp,
                        _NULL if getattr(ref, "source_ref_id", None) else str(ref.id),
                        str(ref.entity_id),
                        _NULL if ref.mapping_id is None else str(ref.mapping_id),
                        _copy_escape(ref.property_name),
                        _copy_escape(ref.value_type),
                        timestamps,
                        cells["value_number"],
                        _NULL
                        if cells["value_string"] == _NULL
                        else _copy_escape(cells["value_string"]),
                        cells["value_boolean"],
                        _NULL
                        if cells["value_datetime"] == _NULL
                        else _copy_escape(cells["value_datetime"]),
                        _NULL
                        if datatable.live_transaction_id is None
                        else str(datatable.live_transaction_id),
                        str(getattr(ref, "source_ref_id", None))
                        if getattr(ref, "source_ref_id", None)
                        else _NULL,
                        getattr(ref, "definition_fingerprint", None) or _NULL,
                    )
                )
                + "\n"
            )
            rows_written += 1
            observations += int(end - start)
            pending += 1
            if pending >= _COPY_BATCH_ROWS or buffer.tell() >= _COPY_BATCH_CHARACTERS:
                flush()
    flush()
    return CacheBuildResult(
        rows_written, observations, missing, len(refs), 0, datatable.live_transaction_id
    )


def rebuild_cache_for_mapping(
    session: Session,
    *,
    mapping_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    now: Any,
    property_chunk: int = 8,
    checkpoint: Any | None = None,
    progress: Any | None = None,
) -> CacheBuildResult:
    """Rebuild one mapping branch using a file-backed source and bounded ref pages.

    Source acquisition and the identity/timestamp sort happen once. Only a
    thousand refs and their current COPY buffer are held on the Python heap
    at a time; the shared grouping index scales with source row count.
    """

    from backend.modules.ontology.timeseries.cache_legacy import rebuild_legacy_cache
    from backend.modules.ontology.timeseries.cache_normalized import rebuild_normalized_cache

    result = rebuild_normalized_cache(
        session,
        mapping_id=mapping_id,
        tenant_id=tenant_id,
        now=now,
        checkpoint=checkpoint,
        progress=progress,
    )
    if result is None:
        result = rebuild_legacy_cache(
            session,
            mapping_id=mapping_id,
            tenant_id=tenant_id,
            now=now,
            property_chunk=property_chunk,
            checkpoint=checkpoint,
            progress=progress,
        )
    result.require_complete()
    return result


def _delete_cached_rows(session: Session, *, refs: Sequence[EntityTimeSeriesPropertyRef]) -> None:
    """Drop the rows being replaced, in bounded batches.

    A rebuild is a replace, and the unique key is the ref -- re-inserting
    without this violates it. Batched because a mapping can carry millions of
    refs and a single IN list of that size plans badly.
    """
    ids = [ref.id for ref in refs]
    for start in range(0, len(ids), 10_000):
        session.execute(
            delete(EntityTimeSeriesCache).where(
                or_(
                    col(EntityTimeSeriesCache.ref_id).in_(ids[start : start + 10_000]),
                    col(EntityTimeSeriesCache.id).in_(ids[start : start + 10_000]),
                )
            )
        )


__all__ = ["CacheBuildResult", "rebuild_cache_for_mapping", "rebuild_cache_for_refs"]
