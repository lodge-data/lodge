"""Bounded native representative-row selection for latest/time-series modes."""

from __future__ import annotations

from collections.abc import Generator, Iterator, Sequence
from contextlib import closing
from typing import Any

from backend.modules.ontology.tabular_mapping.materialization.latest_row_partitions import (
    JOIN_FREE_GATHER_SQL,
    JOINED_GATHER_SQL,
    ORDINAL,
    OUTPUT_POSITION,
    fits_smaller,
    order_positions_by_ordinal,
    ranked_sql,
    select_positions_partitioned,
)
from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionCapacityError,
    NativeReductionStore,
    is_duckdb_out_of_memory,
    quote,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import start_stage
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.selected_arrow import (
    register_selected_arrow_source,
    selected_numbered_batches,
)

_PAGE_ROWS = 256


def native_latest_row_source(
    source: RowSource,
    *,
    identity_columns: Sequence[str],
    recency_column: str | None,
    prefer_last: bool = False,
    preserve_invalid_rows: bool = False,
    preserve_source_values: bool = False,
) -> RowSource | None:
    """Select representatives without retaining an identity-sized Python map."""

    columns = source.columns
    if columns is None or not source.supports_arrow_columns:
        return None
    if source.count == 0:
        empty = RowSource.from_list([])
        empty.source_observation_count = 0
        return empty
    try:
        selection_columns = tuple(
            dict.fromkeys([*identity_columns, *([recency_column] if recency_column else [])])
        )
        store = NativeReductionStore(source, selection_columns, disk_backed=True)
    except NativeReductionCapacityError as exc:
        source.record_event("runtime.native_latest_capacity_failure", items=1)
        raise NativeReductionCapacityError(
            "latest-row reduction exceeded bounded native capacity; "
            "refusing an unbounded Python fallback"
        ) from exc
    started = start_stage()
    # Over-capacity inputs take identity-hash-partitioned ranking and a
    # join-free gather (``latest_row_partitions``) and skip the resident ART
    # indexes. Inputs that fit run the single-statement ranking unchanged.
    over_capacity = False
    try:
        try:
            store.execute(
                "CREATE TABLE lodge_selected_positions AS "
                + ranked_sql(
                    store,
                    identity_columns,
                    recency_column,
                    prefer_last=prefer_last,
                    preserve_invalid_rows=preserve_invalid_rows,
                )
                + f"""
            SELECT row_number() OVER (ORDER BY first_identity_ordinal) - 1
                       AS {quote(OUTPUT_POSITION)},
                   {quote(ORDINAL)}
            FROM ranked WHERE representative_rank = 1
            """
            )
        except Exception as exc:
            if not fits_smaller(exc):
                raise
            source.record_event("runtime.native_latest_partitioned_fallback", items=1)
            select_positions_partitioned(
                store,
                source,
                identity_columns,
                recency_column,
                prefer_last=prefer_last,
                preserve_invalid_rows=preserve_invalid_rows,
            )
            over_capacity = True
        count = int(store.execute("SELECT count(*) FROM lodge_selected_positions").fetchone()[0])
        if preserve_source_values:
            store.execute(
                "CREATE TABLE lodge_source_ordered_positions AS "
                f"SELECT row_number() OVER (ORDER BY {quote(ORDINAL)}) - 1 "
                f"AS {quote(OUTPUT_POSITION)}, {quote(ORDINAL)} "
                "FROM lodge_selected_positions"
            )
            store.execute("DROP TABLE lodge_selected_positions")
            store.execute(
                "ALTER TABLE lodge_source_ordered_positions RENAME TO lodge_selected_positions"
            )
        if not over_capacity:
            _position_index(
                store,
                source,
                f"CREATE UNIQUE INDEX lodge_selected_output_position "
                f"ON lodge_selected_positions ({quote(OUTPUT_POSITION)})",
            )
        source_observations = int(store.execute("SELECT count(*) FROM lodge_source").fetchone()[0])
        store.execute("DROP TABLE lodge_source")
        store.execute("CHECKPOINT")
        store.recycle_connection()
        source.record_runtime("runtime.selected_rows_materialize_native", started, items=count)
        if preserve_source_values:
            source.record_event("runtime.selected_rows_source_backed", items=count)
            return _source_backed_selection(store, source, columns, count, source_observations)
        gather_started = start_stage()
        if not over_capacity and not _joined_gather(store, source, columns):
            order_positions_by_ordinal(store)
            over_capacity = True
        if over_capacity:
            with register_selected_arrow_source(
                store, source, columns, carry_output_positions=True
            ):
                store.execute(JOIN_FREE_GATHER_SQL)
        else:
            _position_index(
                store,
                source,
                f"CREATE UNIQUE INDEX lodge_selected_rows_output_position "
                f"ON lodge_selected_rows ({quote(OUTPUT_POSITION)})",
            )
        store.execute("DROP TABLE lodge_selected_positions")
        store.execute("CHECKPOINT")
        store.recycle_connection()
        source.record_runtime(
            "runtime.selected_rows_gather_native",
            gather_started,
            items=count,
        )
    except NativeReductionCapacityError as exc:
        store.close()
        source.record_event("runtime.native_latest_capacity_failure", items=1)
        raise NativeReductionCapacityError(
            "latest-row reduction exceeded bounded native capacity; "
            "refusing an unbounded Python fallback"
        ) from exc
    except BaseException:
        store.close()
        raise

    def _pages(selected_columns: Sequence[str]) -> Generator[list[dict[str, Any]], None, None]:
        if not selected_columns:
            for start in range(0, count, _PAGE_ROWS):
                source.probe()
                yield [{} for _ in range(min(_PAGE_ROWS, count - start))]
            return
        connection = store.additional_connection()
        selected = ", ".join(quote(column) for column in selected_columns)
        cursor = store.execute(
            f"SELECT {selected} FROM lodge_selected_rows ORDER BY {quote(OUTPUT_POSITION)}",
            connection=connection,
        )
        try:
            for batch in cursor.to_arrow_reader(batch_size=_PAGE_ROWS):
                source.probe()
                yield batch.to_pylist()
        finally:
            store.close_connection(connection)

    def _rows() -> Iterator[dict[str, Any]]:
        pages = _pages(columns)
        try:
            while True:
                started_at = start_stage()
                page: list[dict[str, Any]] = []
                try:
                    page = next(pages)
                except StopIteration:
                    return
                finally:
                    # Record before yielding: consumer SQL and Python work
                    # belong to preparation/persistence, not the native reader.
                    source.record_runtime(
                        "runtime.selected_rows_read_native", started_at, items=len(page)
                    )
                yield from page
        finally:
            pages.close()

    def _columns(selected_columns: Sequence[str]) -> Iterator[tuple[Any, ...]]:
        for page in _pages(selected_columns):
            yield from (tuple(row[column] for column in selected_columns) for row in page)

    return RowSource(
        count=count,
        columns=columns,
        factory=_rows,
        columns_factory=_columns,
        take=lambda positions: _read_positions(store, columns, positions),
        close=store.close,
        stage_timings=source._stage_timings,
        probe=source._probe,
        progress_override=source._progress_override,
        native_store=store,
        source_observation_count=source_observations,
    )


def _source_backed_selection(
    store: NativeReductionStore,
    source: RowSource,
    columns: Sequence[str],
    count: int,
    source_observations: int,
) -> RowSource:
    """Read selected original rows by ordinal without coercing mixed value types."""

    def rows_at(output_positions: Sequence[int]) -> list[dict[str, Any]]:
        requested = [int(position) for position in output_positions]
        if not requested:
            return []
        connection = store.additional_connection()
        try:
            placeholders = ",".join("?" for _ in requested)
            selected = store.execute(
                f"SELECT {quote(OUTPUT_POSITION)}, {quote(ORDINAL)} "
                "FROM lodge_selected_positions "
                f"WHERE {quote(OUTPUT_POSITION)} IN ({placeholders})",
                requested,
                connection=connection,
            ).fetchall()
        finally:
            store.close_connection(connection)
        if len(selected) != len(requested):
            raise ValueError("native selection is missing a selected source position")
        by_output = {int(output): int(ordinal) for output, ordinal in selected}
        physical = sorted(set(by_output.values()))
        fetched = source.take_rows(physical)
        if len(fetched) != len(physical):
            raise ValueError("native selection references a missing source row")
        by_physical = dict(zip(physical, fetched))
        return [by_physical[by_output[position]] for position in requested]

    def positions() -> Generator[int, None, None]:
        connection = store.additional_connection()
        try:
            cursor = store.execute(
                f"SELECT {quote(ORDINAL)} FROM lodge_selected_positions ORDER BY {quote(ORDINAL)}",
                connection=connection,
            )
            for batch in cursor.to_arrow_reader(batch_size=5_000):
                source.probe()
                yield from (int(position) for position in batch.column(0).to_pylist())
        finally:
            store.close_connection(connection)

    def selected_items(items: Iterator[Any]) -> Iterator[Any]:
        with closing(positions()) as selected:
            position = next(selected, None)
            for ordinal, item in enumerate(items):
                if position is None:
                    return
                if ordinal == position:
                    yield item
                    position = next(selected, None)
            if position is not None:
                raise ValueError("native selection references a missing source row")

    def rows() -> Iterator[dict[str, Any]]:
        items = iter(source)
        try:
            yield from selected_items(items)
        finally:
            close = getattr(items, "close", None)
            if close is not None:
                close()

    def selected_columns(selected: Sequence[str]) -> Iterator[tuple[Any, ...]]:
        items = source.iter_columns(selected)
        try:
            yield from selected_items(items)
        finally:
            close = getattr(items, "close", None)
            if close is not None:
                close()

    def arrow_columns(selected: Sequence[str]) -> Iterator[Any]:
        batches = source.iter_arrow_columns(selected)
        if batches is None:
            raise ValueError("selected source has no Arrow reader")
        with closing(positions()) as selected_positions:
            try:
                for batch in selected_numbered_batches(batches, selected_positions):
                    yield batch.remove_column(batch.schema.get_field_index(ORDINAL))
            finally:
                close = getattr(batches, "close", None)
                if close is not None:
                    close()

    return RowSource(
        count=count,
        columns=columns,
        factory=rows,
        columns_factory=selected_columns,
        arrow_columns_factory=arrow_columns,
        take=rows_at,
        close=store.close,
        stage_timings=source._stage_timings,
        probe=source._probe,
        progress_override=source._progress_override,
        native_store=store,
        source_observation_count=source_observations,
    )


def _joined_gather(store: NativeReductionStore, source: RowSource, columns: Sequence[str]) -> bool:
    """Run the in-bound gather; False when it does not fit and nothing was kept."""

    try:
        with register_selected_arrow_source(store, source, columns):
            store.execute(JOINED_GATHER_SQL)
    except Exception as exc:
        if not fits_smaller(exc):
            raise
        source.record_event("runtime.native_latest_join_free_gather_fallback", items=1)
        store.execute("DROP TABLE IF EXISTS lodge_selected_rows")
        store.recycle_connection()
        return False
    return True


def _position_index(store: NativeReductionStore, source: RowSource, statement: str) -> None:
    """Build a point-lookup index unless it cannot fit.

    DuckDB keeps ART indexes resident; they cannot spill. Positions are unique
    by construction and output reads scan in position order, so a selection
    that cannot hold the index stays correct without it; ``take`` then scans.
    """

    try:
        store.execute(statement)
    except Exception as exc:
        if not is_duckdb_out_of_memory(exc):
            raise
        source.record_event("runtime.native_latest_index_skipped", items=1)
        store.recycle_connection()


def _read_positions(
    store: NativeReductionStore,
    columns: Sequence[str],
    positions: Sequence[int],
) -> list[dict[str, Any]]:
    requested = [int(position) for position in positions]
    if not requested:
        return []
    unique = sorted(set(requested))
    placeholders = ",".join("?" for _ in unique)
    selected = ", ".join(quote(column) for column in (OUTPUT_POSITION, *columns))
    rows = (
        store.execute(
            f"SELECT {selected} FROM lodge_selected_rows "
            f"WHERE {quote(OUTPUT_POSITION)} IN ({placeholders})",
            unique,
        )
        .to_arrow_table()
        .to_pylist()
    )
    by_position = {row.pop(OUTPUT_POSITION): row for row in rows}
    return [by_position[position] for position in requested if position in by_position]


__all__ = ["native_latest_row_source"]
