"""Bounded reconstruction of partitioned native aggregate rows."""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from typing import Any

from backend.modules.ontology.tabular_mapping.materialization.aggregate import (
    AGGREGATE_CONFLICT_COLUMNS,
    AGGREGATE_OBSERVED_VALUES,
)
from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionStore,
    quote,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import start_stage
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource

_GROUP = "__lodge_aggregate_group"
_OBSERVED_BYTES = "__lodge_aggregate_observed_bytes"
_OBSERVED_JSON = "__lodge_aggregate_observed_json"
_PAGE_ROWS = 256
_OUTPUT_PAGE_OBSERVED_BYTES = 8 * 1024 * 1024


class NativeAggregateOutputMixin:
    """Output storage and readers shared by the native aggregate reducer."""

    store: NativeReductionStore
    rows: RowSource
    columns: list[str]
    identity_columns: list[str]
    value_columns: list[str]
    summary_table_by_index: dict[int, int]
    count: int

    def iter_rows(self) -> Iterator[dict[str, Any]]:
        raise NotImplementedError

    def _decode_safe_json(self, value: Any, column: str) -> Any:
        raise NotImplementedError

    def iter_columns(self, columns: Sequence[str]) -> Iterator[tuple[Any, ...]]:
        if AGGREGATE_OBSERVED_VALUES in columns:
            return (tuple(row.get(column) for column in columns) for row in self.iter_rows())
        return (
            tuple(row[column] for column in columns)
            for page in self._iter_projected_pages(
                columns, runtime_name="runtime.aggregate_output_projection_native"
            )
            for row in page
        )

    def take_rows(self, positions: Sequence[int]) -> list[dict[str, Any]]:
        wanted = sorted(set(int(position) for position in positions))
        if not wanted:
            return []
        return list(self._iter_output_rows(positions=wanted))

    def _build_output(self) -> None:
        started = start_stage()
        identities = ", ".join(f"s.{quote(column)}" for column in self.identity_columns)
        self.store.register_materialized_source(self.identity_columns)
        try:
            self.store.execute(
                f"""
                CREATE TABLE lodge_aggregate_identity_output AS
                SELECT row_number() OVER (ORDER BY b.first_ordinal) - 1 AS output_position,
                       b.{quote(_GROUP)}, b.first_ordinal, {identities}
                FROM lodge_aggregate_base b
                JOIN lodge_source s ON s."__lodge_prepare_ordinal" = b.first_ordinal
                """
            )
        finally:
            self.store.release_registered_source()
        self.store.execute("DROP TABLE lodge_aggregate_base")
        self.store.execute("CHECKPOINT")
        self.store.recycle_connection()
        self.store.execute(
            """
            CREATE TABLE lodge_aggregate_observed_sizes AS
            SELECT group_id, coalesce(sum(value_bytes), 0) AS observed_bytes
            FROM lodge_aggregate_observed GROUP BY group_id
            """
        )
        if self.value_columns:
            self.store.execute(
                f"""
                CREATE TABLE lodge_aggregate_observed_output AS
                WITH per_column AS (
                    SELECT group_id, column_index,
                           '[' || string_agg(
                               substr(values_json, 2, length(values_json) - 2),
                               ',' ORDER BY chunk_index
                           ) || ']' AS values_json
                    FROM lodge_aggregate_observed GROUP BY group_id, column_index
                )
                SELECT group_id,
                       '{{' || string_agg(
                           to_json({self._observed_column_name()}) || ':' || values_json,
                           ',' ORDER BY column_index
                       ) || '}}' AS observed_json
                FROM per_column GROUP BY group_id
                """
            )
        else:
            self.store.execute(
                "CREATE TABLE lodge_aggregate_observed_output "
                "(group_id VARCHAR, observed_json VARCHAR)"
            )
        self.store.execute(
            """
            CREATE TABLE lodge_aggregate_conflict_lists AS
            SELECT group_id, list(column_name ORDER BY column_name) AS conflict_columns
            FROM lodge_aggregate_conflicts GROUP BY group_id
            """
        )
        identities = ", ".join(f"i.{quote(column)}" for column in self.identity_columns)
        self.store.execute(
            f"""
            CREATE TABLE lodge_aggregate_output AS
            SELECT i.output_position, i.{quote(_GROUP)}, i.first_ordinal, {identities},
                   coalesce(o.observed_bytes, 0) AS {quote(_OBSERVED_BYTES)},
                   coalesce(v.observed_json, '{{}}') AS {quote(_OBSERVED_JSON)},
                   coalesce(c.conflict_columns, []::VARCHAR[]) AS
                       {quote(AGGREGATE_CONFLICT_COLUMNS)}
            FROM lodge_aggregate_identity_output i
            LEFT JOIN lodge_aggregate_observed_sizes o
              ON o.group_id = i.{quote(_GROUP)}
            LEFT JOIN lodge_aggregate_conflict_lists c
              ON c.group_id = i.{quote(_GROUP)}
            LEFT JOIN lodge_aggregate_observed_output v
              ON v.group_id = i.{quote(_GROUP)}
            """
        )
        self.store.execute(
            "CREATE UNIQUE INDEX lodge_aggregate_output_position "
            "ON lodge_aggregate_output (output_position)"
        )
        for table in (
            "lodge_aggregate_observed_sizes",
            "lodge_aggregate_conflict_lists",
            "lodge_aggregate_conflicts",
            "lodge_aggregate_observed",
            "lodge_aggregate_observed_output",
            "lodge_aggregate_identity_output",
        ):
            self.store.execute(f"DROP TABLE {table}")
        self.store.execute("CHECKPOINT")
        self.store.recycle_connection()
        self.rows.record_runtime(
            "runtime.aggregate_output_materialize",
            started,
            items=self.count,
        )

    def _iter_output_rows(
        self, *, positions: Sequence[int] | None = None
    ) -> Iterator[dict[str, Any]]:
        columns = [*self.columns, AGGREGATE_CONFLICT_COLUMNS]
        for page in self._iter_projected_pages(columns, positions=positions, observed=True):
            started = start_stage()
            observed_items = 0
            for row in page:
                observed = json.loads(row.pop(_OBSERVED_JSON))
                for column, values in observed.items():
                    observed_items += len(values)
                    observed[column] = [self._decode_safe_json(value, column) for value in values]
                row[AGGREGATE_OBSERVED_VALUES] = observed
            self.rows.record_runtime(
                "runtime.aggregate_observed_lookup_and_json_decode",
                started,
                items=observed_items,
            )
            yield from page

    def _iter_projected_pages(
        self,
        columns: Sequence[str],
        *,
        positions: Sequence[int] | None = None,
        observed: bool = False,
        runtime_name: str = "runtime.aggregate_output_read_native",
    ) -> Iterator[list[dict[str, Any]]]:
        if positions is None:
            yield from self._iter_streamed_pages(
                columns, observed=observed, runtime_name=runtime_name
            )
            return
        base = [column for column in columns if column in self.identity_columns]
        if observed:
            base.append(_OBSERVED_JSON)
        if AGGREGATE_CONFLICT_COLUMNS in columns:
            base.append(AGGREGATE_CONFLICT_COLUMNS)
        for output_page in self._output_position_pages(positions):
            started = start_stage()
            page = self._read_position_page("lodge_aggregate_output", base, output_page)
            for table_index, value_columns in self._value_requests(columns):
                values = self._read_position_page(
                    f"lodge_aggregate_values_{table_index}", value_columns, output_page
                )
                _merge_position_rows(page, values)
            _remove_positions(page)
            self.rows.record_runtime(runtime_name, started, items=len(page))
            yield page

    def _read_position_page(
        self, table: str, columns: Sequence[str], positions: Sequence[int]
    ) -> list[dict[str, Any]]:
        selected = ", ".join(quote(column) for column in ("output_position", *columns))
        if positions[-1] - positions[0] + 1 == len(positions):
            predicate = "output_position BETWEEN ? AND ?"
            parameters: Sequence[Any] = [positions[0], positions[-1]]
        else:
            placeholders = ",".join("?" for _ in positions)
            predicate = f"output_position IN ({placeholders})"
            parameters = positions
        return (
            self.store.execute(
                f"SELECT {selected} FROM {table} WHERE {predicate} ORDER BY output_position",
                parameters,
            )
            .to_arrow_table()
            .to_pylist()
        )

    def _iter_streamed_pages(
        self, columns: Sequence[str], *, observed: bool, runtime_name: str
    ) -> Iterator[list[dict[str, Any]]]:
        import pyarrow as pa

        base = ["output_position"]
        if observed:
            base.append(_OBSERVED_JSON)
        base.extend(column for column in columns if column in self.identity_columns)
        if AGGREGATE_CONFLICT_COLUMNS in columns:
            base.append(AGGREGATE_CONFLICT_COLUMNS)
        requests = [("lodge_aggregate_output", base)]
        requests.extend(
            (f"lodge_aggregate_values_{index}", ["output_position", *values])
            for index, values in self._value_requests(columns)
        )
        connections: list[Any] = []
        try:
            readers = []
            for table, requested in requests:
                connection = self.store.additional_connection()
                connections.append(connection)
                cursor = self.store.execute(
                    f"SELECT {', '.join(quote(column) for column in requested)} "
                    f"FROM {table} ORDER BY output_position",
                    connection=connection,
                )
                readers.append(iter(cursor.to_arrow_reader(batch_size=_PAGE_ROWS)))
            for base_batch in readers[0]:
                started = start_stage()
                arrays = {
                    name: base_batch.column(index) for index, name in enumerate(requests[0][1])
                }
                positions = arrays["output_position"].to_pylist()
                for reader, (_table, requested) in zip(readers[1:], requests[1:]):
                    batch = next(reader)
                    if batch.column(0).to_pylist() != positions:
                        raise RuntimeError("aggregate output partitions lost row alignment")
                    arrays.update(
                        (name, batch.column(index))
                        for index, name in enumerate(requested[1:], start=1)
                    )
                values = [column for column in columns if column in self.value_columns]
                names = [*base, *values]
                page = pa.Table.from_arrays(
                    [arrays[name] for name in names], names=names
                ).to_pylist()
                _remove_positions(page)
                self.rows.record_runtime(runtime_name, started, items=len(page))
                yield page
            if any(next(reader, None) is not None for reader in readers[1:]):
                raise RuntimeError("aggregate output partitions have different lengths")
        finally:
            for connection in connections:
                self.store.close_connection(connection)

    def _value_requests(self, columns: Sequence[str]) -> Iterator[tuple[int, list[str]]]:
        for table_index in sorted(set(self.summary_table_by_index.values())):
            values = [
                column
                for column in columns
                if column in self.value_columns
                and self.summary_table_by_index[self.value_columns.index(column)] == table_index
            ]
            if values:
                yield table_index, values

    def _observed_column_name(self) -> str:
        cases = " ".join(
            f"WHEN {index} THEN {_sql_string(column)}"
            for index, column in enumerate(self.value_columns)
        )
        return f"CASE column_index {cases} END"

    def _output_position_pages(self, positions: Sequence[int] | None) -> Iterator[list[int]]:
        connection = self.store.additional_connection()
        parameters: Sequence[Any] = ()
        where = ""
        if positions is not None:
            placeholders = ",".join("?" for _ in positions)
            where = f"WHERE output_position IN ({placeholders})"
            parameters = positions
        cursor = self.store.execute(
            f"SELECT output_position, {quote(_OBSERVED_BYTES)} "
            f"FROM lodge_aggregate_output {where} ORDER BY output_position",
            parameters,
            connection=connection,
        )
        page: list[int] = []
        page_bytes = 0
        try:
            while rows := cursor.fetchmany(_PAGE_ROWS):
                for position, observed_bytes in rows:
                    if page and (
                        len(page) >= _PAGE_ROWS
                        or page_bytes + int(observed_bytes) > _OUTPUT_PAGE_OBSERVED_BYTES
                    ):
                        yield page
                        page, page_bytes = [], 0
                    page.append(int(position))
                    page_bytes += int(observed_bytes)
            if page:
                yield page
        finally:
            self.store.close_connection(connection)


def _merge_position_rows(page: list[dict[str, Any]], values: list[dict[str, Any]]) -> None:
    for row, additions in zip(page, values, strict=True):
        if row["output_position"] != additions.pop("output_position"):
            raise RuntimeError("aggregate output partitions lost row alignment")
        row.update(additions)


def _remove_positions(page: list[dict[str, Any]]) -> None:
    for row in page:
        row.pop("output_position")


def _sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


__all__ = ["NativeAggregateOutputMixin"]
