"""Fake row streams for tests that inject rows without building parquet.

Materialization reads its rows through ``open_row_stream`` so the whole table
never lives in memory at once (see ``RowSource``). Tests that used to hand it
a list via a faked ``read_rows`` need to hand it a stream instead; this builds
one from a plain list of dicts.

Deliberately yields in SEVERAL batches rather than one. Every stage of a run
iterates the stream independently, and relationship resolution keys its
structures by global row index -- a fake that returned everything in a single
batch would hide an off-by-one across batch boundaries, which is exactly the
class of bug the real batching can introduce.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from backend.core.tables.storage.row_scan import RowPredicates, filter_rows
from backend.core.tables.storage.tiered_read import TieredRowStream


def _snapshot_token(datatable: Any) -> str | None:
    if datatable.live_transaction_id is not None:
        return f"transaction:{datatable.live_transaction_id}"
    if datatable.archived_parquet_key:
        return f"archive:{datatable.archived_parquet_key}"
    return None


def fake_row_stream(
    rows: list[dict[str, Any]],
    *,
    batch_size: int = 2,
    row_filter: RowPredicates | None = None,
) -> TieredRowStream:
    """A ``TieredRowStream`` over ``rows``, re-iterable and batched.

    Honours ``row_filter`` exactly as the real stream does, so a mapping with
    a filter is tested against the filtered sequence rather than silently
    against every row.
    """
    columns: list[str] = []
    for row in rows:
        for key in row:
            if key not in columns:
                columns.append(key)
    row_count = len(rows)
    rows = filter_rows(rows, row_filter or {})

    def _batches() -> Iterator[list[dict[str, Any]]]:
        for start in range(0, len(rows), max(1, batch_size)):
            yield rows[start : start + max(1, batch_size)]

    return TieredRowStream(
        columns=columns,
        source="transaction",
        row_count=row_count,
        iter_batches=_batches,
    )


def fake_open_row_stream(rows: list[dict[str, Any]], *, batch_size: int = 2) -> Any:
    """A drop-in replacement for ``open_row_stream`` that serves ``rows``.

    Accepts and ignores the real signature's arguments so a test can patch it
    over the module attribute without caring which datatable is asked for.
    """

    @contextmanager
    def _open(
        *_args: Any, row_filter: RowPredicates | None = None, **_kwargs: Any
    ) -> Iterator[TieredRowStream]:
        yield fake_row_stream(rows, batch_size=batch_size, row_filter=row_filter)

    return _open


def fake_open_row_stream_by_table(
    rows_by_table: dict[Any, list[dict[str, Any]]],
    *,
    batch_size: int = 2,
    columns_fallback: bool = True,
) -> Any:
    """Like :func:`fake_open_row_stream` but serves per-DataTable fixtures.

    Mirrors the faked ``read_rows`` it replaces: an unknown table yields no
    rows, and with no rows the columns fall back to the DataTable's declared
    schema so a caller reading ``columns`` still sees the real shape.
    """

    @contextmanager
    def _open(
        _session: Any,
        datatable: Any,
        *,
        limit: int | None = None,
        row_filter: RowPredicates | None = None,
        **_kwargs: Any,
    ) -> Iterator[TieredRowStream]:
        rows = list(rows_by_table.get(datatable.id, []))
        if limit is not None:
            rows = rows[:limit]
        stream = fake_row_stream(rows, batch_size=batch_size, row_filter=row_filter)
        stream.snapshot_token = _snapshot_token(datatable)
        if not rows and columns_fallback:
            stream = TieredRowStream(
                columns=[str(c["name"]) for c in (datatable.columns or [])],
                source=stream.source,
                row_count=0,
                iter_batches=stream.iter_batches,
                snapshot_token=stream.snapshot_token,
            )
        yield stream

    return _open


def fake_arrow_open_row_stream_by_table(
    rows_by_table: dict[Any, list[dict[str, Any]]], *, batch_size: int = 2
) -> Any:
    """Serve test rows with the projected Arrow capability of persisted tiers."""

    import pyarrow as pa

    @contextmanager
    def _open(
        _session: Any,
        datatable: Any,
        *,
        row_filter: RowPredicates | None = None,
        **_kwargs: Any,
    ) -> Iterator[TieredRowStream]:
        raw = list(rows_by_table.get(datatable.id, []))
        rows = filter_rows(raw, row_filter or {})
        columns = [str(column["name"]) for column in (datatable.columns or [])]
        schema = pa.schema([(name, pa.string()) for name in columns])
        table = pa.Table.from_pylist(rows, schema=schema)

        def _arrow(selected: Sequence[str]) -> Iterator[Any]:
            arrays = [
                table.column(name) if name in table.column_names else pa.nulls(table.num_rows)
                for name in selected
            ]
            yield from pa.table(arrays, names=selected).to_batches(max_chunksize=batch_size)

        def _batches() -> Iterator[list[dict[str, Any]]]:
            for batch in _arrow(columns):
                yield batch.to_pylist()

        def _column_batches(selected: Sequence[str]) -> Iterator[list[tuple[Any, ...]]]:
            for batch in _arrow(selected):
                values = [column.to_pylist() for column in batch.columns]
                yield list(zip(*values))

        def _take(positions: Sequence[int]) -> list[dict[str, Any]]:
            return table.take(positions).to_pylist()

        yield TieredRowStream(
            columns=columns,
            source="transaction",
            row_count=len(raw),
            iter_batches=_batches,
            iter_columns=_column_batches,
            iter_arrow_columns=_arrow,
            take_rows=_take,
            snapshot_token=_snapshot_token(datatable),
        )

    return _open


__all__ = [
    "fake_arrow_open_row_stream_by_table",
    "fake_open_row_stream",
    "fake_open_row_stream_by_table",
    "fake_row_stream",
]
