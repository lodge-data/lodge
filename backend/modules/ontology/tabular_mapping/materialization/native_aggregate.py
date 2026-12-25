"""Spillable aggregate-per-identity preparation over Arrow source batches."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime, time, tzinfo
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.materialization.aggregate import (
    AGGREGATE_CONFLICT_COLUMNS,
    AGGREGATE_OBSERVED_VALUES,
)
from backend.modules.ontology.tabular_mapping.materialization.native_aggregate_output import (
    NativeAggregateOutputMixin,
)
from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionStore,
)
from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    quote as _quote,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import start_stage
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource

_GROUP = "__lodge_aggregate_group"
_ORDINAL = "__lodge_prepare_ordinal"
_PARTITION_WIDTH = 8
_OBSERVED_STORAGE_CHUNK_VALUES = 256
_MAX_OBSERVED_VALUES_PER_ROW = 100_000
_MAX_OBSERVED_BYTES_PER_ROW = 16 * 1024 * 1024
_OBSERVED_BYTES = "__lodge_aggregate_observed_bytes"
_OBSERVED_JSON = "__lodge_aggregate_observed_json"


def native_aggregate_row_source(
    rows: RowSource,
    *,
    identity_columns: Sequence[str],
    allow_blank_identity_values: bool,
    preserve_first_columns: set[str],
) -> RowSource | None:
    columns = rows.columns
    if columns is None or not rows.supports_arrow_columns:
        return None
    if rows.count == 0:
        return RowSource.from_list([])
    store = NativeReductionStore(rows, identity_columns, materialize=False, disk_backed=True)
    try:
        aggregate = _NativeAggregateRows(
            store,
            rows=rows,
            columns=columns,
            identity_columns=identity_columns,
            allow_blank_identity_values=allow_blank_identity_values,
            preserve_first_columns=preserve_first_columns,
        )
    except Exception:
        store.close()
        raise
    if aggregate.passthrough:
        store.close()
        return rows
    return RowSource(
        count=aggregate.count,
        columns=[*columns, AGGREGATE_CONFLICT_COLUMNS, AGGREGATE_OBSERVED_VALUES],
        factory=aggregate.iter_rows,
        columns_factory=aggregate.iter_columns,
        take=aggregate.take_rows,
        close=store.close,
    )


class _NativeAggregateRows(NativeAggregateOutputMixin):
    def __init__(
        self,
        store: NativeReductionStore,
        *,
        rows: RowSource,
        columns: Sequence[str],
        identity_columns: Sequence[str],
        allow_blank_identity_values: bool,
        preserve_first_columns: set[str],
    ) -> None:
        self.store = store
        self.rows = rows
        self.columns = list(columns)
        self.identity_columns = list(identity_columns)
        self.preserve_first_columns = preserve_first_columns
        self.value_columns = [column for column in columns if column not in identity_columns]
        self.summary_table_by_index: dict[int, int] = {}
        self._allow_blank = allow_blank_identity_values
        self._time_stage("runtime.aggregate_identity_group", self._build_base, items=rows.count)
        self.count = int(
            self.store.execute("SELECT count(*) FROM lodge_aggregate_base").fetchone()[0]
        )
        self.passthrough = bool(
            self.count == rows.count
            and self.store.execute(
                "SELECT coalesce(bool_and(group_rows = 1), true) FROM lodge_aggregate_base"
            ).fetchone()[0]
        )
        if self.passthrough:
            self._record_selection("unique_passthrough", 0)
            return
        self._time_stage(
            "runtime.aggregate_source_spool",
            lambda: self.store.materialize_source(rows, self.columns),
            items=rows.count,
        )
        estimate = self.store.source_estimate
        self._record_selection(
            "native_byte_admitted",
            0 if estimate is None else estimate.estimated_encoded_bytes,
        )
        self._time_stage(
            "runtime.aggregate_partition_reduce",
            self._build_partitions,
            items=len(self.value_columns),
        )
        self._time_stage(
            "runtime.aggregate_conflict_limit_validation",
            self._validate_observed_limits,
            items=self.count,
        )
        self._build_output()

    def _time_stage(self, name: str, operation: Callable[[], None], *, items: int) -> None:
        started = start_stage()
        try:
            operation()
        finally:
            self.rows.record_runtime(name, started, items=items)

    def _record_selection(self, selection: str, estimated_bytes: int) -> None:
        budget = self.store.resource_budget
        measurements = {
            "estimated_bytes": estimated_bytes,
            "current_rss_bytes": budget.current_rss_bytes,
            "configured_worker_limit_bytes": budget.configured_worker_limit_bytes,
            "detected_cgroup_limit_bytes": budget.detected_cgroup_limit_bytes or 0,
            "current_cgroup_usage_bytes": budget.current_cgroup_usage_bytes or 0,
            "worker_limit_bytes": budget.worker_limit_bytes,
            "reserve_bytes": budget.reserve_bytes,
            "per_job_limit_bytes": budget.per_job_limit_bytes,
            "process_headroom_bytes": budget.process_headroom_bytes,
            "admitted_incremental_bytes": budget.admitted_incremental_bytes,
            "scratch_limit_bytes": self.store.scratch_limit_bytes,
        }
        for measurement, value in measurements.items():
            self.rows.record_event(
                f"runtime.aggregate_selection.{selection}.{measurement}", items=value
            )

    def iter_rows(self) -> Iterator[dict[str, Any]]:
        yield from self._iter_output_rows()

    def _build_base(self) -> None:
        self.store.execute(
            f"""
            CREATE TABLE lodge_aggregate_base AS
            SELECT {self._group_key()} AS {_quote(_GROUP)},
                   min({_quote(_ORDINAL)}) AS first_ordinal,
                   count(*) AS group_rows
            FROM lodge_source WHERE {self._valid_identity()}
            GROUP BY {_quote(_GROUP)}
            """
        )
        self.store.release_registered_source()
        self.store.execute(
            f"CREATE INDEX lodge_aggregate_base_group ON lodge_aggregate_base ({_quote(_GROUP)})"
        )
        self.store.execute("CHECKPOINT")
        self.store.recycle_connection()

    def _build_partitions(self) -> None:
        self.store.execute(
            "CREATE TABLE lodge_aggregate_observed "
            "(group_id VARCHAR, column_index INTEGER, chunk_index BIGINT, "
            "value_count INTEGER, value_bytes BIGINT, values_json VARCHAR)"
        )
        self.store.execute(
            "CREATE TABLE lodge_aggregate_conflicts (group_id VARCHAR, column_name VARCHAR)"
        )
        starts = range(0, len(self.value_columns), _PARTITION_WIDTH)
        for table_index, start in enumerate(starts):
            indexes = list(range(start, min(start + _PARTITION_WIDTH, len(self.value_columns))))
            for index in indexes:
                self.summary_table_by_index[index] = table_index
            partition_columns = [self.value_columns[index] for index in indexes]
            values = ", ".join(_quote(column) for column in partition_columns)
            self.store.register_materialized_source([*self.identity_columns, *partition_columns])
            try:
                self.store.execute(
                    f"""
                    CREATE TABLE lodge_aggregate_raw_{table_index} AS
                    SELECT {self._group_key()} AS {_quote(_GROUP)},
                           {_quote(_ORDINAL)}, {values}
                    FROM lodge_source WHERE {self._valid_identity()}
                    """
                )
            finally:
                self.store.release_registered_source()
            reductions: list[str] = []
            for index in indexes:
                column = self.value_columns[index]
                expression = _quote(column)
                kind = self.store.column_type(column)
                valid = self._present(expression, kind)
                equality = self._equality_key(expression, kind)
                reductions.extend(
                    (
                        f"first({expression} ORDER BY {_quote(_ORDINAL)}) "
                        f"FILTER (WHERE {valid}) AS {_quote(f'candidate_{index}')}",
                        f"count(DISTINCT {equality}) FILTER (WHERE {valid}) > 1 "
                        f"AS {_quote(f'conflict_{index}')}",
                    )
                )
            self.store.execute(
                f"""
                CREATE TABLE lodge_aggregate_summary_{table_index} AS
                SELECT {_quote(_GROUP)}, {", ".join(reductions)}
                FROM lodge_aggregate_raw_{table_index}
                GROUP BY {_quote(_GROUP)}
                """
            )
            flags = self.store.execute(
                "SELECT "
                + ", ".join(f"bool_or({_quote(f'conflict_{index}')})" for index in indexes)
                + f" FROM lodge_aggregate_summary_{table_index}"
            ).fetchone()
            for index, conflict in zip(indexes, flags):
                if conflict:
                    self._append_observed(table_index, index)
                    self.store.execute(
                        "INSERT INTO lodge_aggregate_conflicts "
                        f"SELECT {_quote(_GROUP)}, {_sql_string(self.value_columns[index])} "
                        f"FROM lodge_aggregate_summary_{table_index} "
                        f"WHERE {_quote(f'conflict_{index}')}"
                    )
            output_values = ", ".join(
                f"{self._output_value(index)} AS {_quote(self.value_columns[index])}"
                for index in indexes
            )
            self.store.execute(
                f"""
                CREATE TABLE lodge_aggregate_values_{table_index} AS
                SELECT row_number() OVER (ORDER BY b.first_ordinal) - 1 AS output_position,
                       {output_values}
                FROM lodge_aggregate_base b
                JOIN lodge_aggregate_raw_{table_index} p
                  ON p.{_quote(_GROUP)} = b.{_quote(_GROUP)}
                 AND p.{_quote(_ORDINAL)} = b.first_ordinal
                JOIN lodge_aggregate_summary_{table_index} s{table_index}
                  ON s{table_index}.{_quote(_GROUP)} = b.{_quote(_GROUP)}
                """
            )
            self.store.execute(
                f"CREATE UNIQUE INDEX lodge_aggregate_values_{table_index}_position "
                f"ON lodge_aggregate_values_{table_index} (output_position)"
            )
            self.store.execute(f"DROP TABLE lodge_aggregate_raw_{table_index}")
            self.store.execute(f"DROP TABLE lodge_aggregate_summary_{table_index}")
        self.store.execute(
            "CREATE INDEX lodge_aggregate_observed_group ON lodge_aggregate_observed (group_id)"
        )
        self.store.execute("CHECKPOINT")
        self.store.recycle_connection()

    def _validate_observed_limits(self) -> None:
        oversized = self.store.execute(
            """
            SELECT group_id, sum(value_count) AS value_count,
                   coalesce(sum(value_bytes), 0) AS value_bytes
            FROM lodge_aggregate_observed GROUP BY group_id
            HAVING sum(value_count) > ? OR value_bytes > ? LIMIT 1
            """,
            [_MAX_OBSERVED_VALUES_PER_ROW, _MAX_OBSERVED_BYTES_PER_ROW],
        ).fetchone()
        if oversized is None:
            return
        raise MappingValidationError(
            "aggregate_per_identity conflict metadata exceeds the supported "
            f"per-entity limit of {_MAX_OBSERVED_VALUES_PER_ROW} distinct values "
            f"or {_MAX_OBSERVED_BYTES_PER_ROW} encoded bytes; identity group has "
            f"{int(oversized[1])} values and {int(oversized[2])} bytes"
        )

    def _append_observed(self, table_index: int, index: int) -> None:
        column = self.value_columns[index]
        expression = _quote(column)
        kind = self.store.column_type(column)
        valid = self._present(expression, kind)
        safe_json = self._safe_json(expression, kind)
        equality = self._equality_key(expression, kind)
        self.store.execute(
            f"""
            INSERT INTO lodge_aggregate_observed
            WITH observations AS (
                SELECT {_quote(_GROUP)} AS group_id, {_quote(_ORDINAL)} AS ordinal,
                       {equality} AS equality_key, {safe_json} AS json_key,
                       {safe_json} AS safe_json
                FROM lodge_aggregate_raw_{table_index} WHERE {valid}
            ), annotated AS (
                SELECT *, first_value(equality_key) OVER bucket AS first_equality_key,
                       min(ordinal) OVER bucket AS first_ordinal
                FROM observations
                WINDOW bucket AS (PARTITION BY group_id ORDER BY ordinal
                    ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)
            ), conflict_points AS (
                SELECT *, min(ordinal) FILTER (WHERE equality_key != first_equality_key)
                    OVER (PARTITION BY group_id) AS first_conflict
                FROM annotated
            ), eligible AS (
                SELECT *, row_number() OVER (
                    PARTITION BY group_id, json_key ORDER BY ordinal
                ) AS json_occurrence
                FROM conflict_points
                WHERE first_conflict IS NOT NULL
                  AND (ordinal = first_ordinal OR ordinal >= first_conflict)
            ), numbered AS (
                SELECT *, row_number() OVER (
                    PARTITION BY group_id ORDER BY ordinal
                ) - 1 AS value_index
                FROM eligible WHERE json_occurrence = 1
            )
            SELECT group_id, {index},
                   value_index // {_OBSERVED_STORAGE_CHUNK_VALUES} AS chunk_index,
                   count(*) AS value_count,
                   sum(octet_length(encode(safe_json))) AS value_bytes,
                   '[' || string_agg(safe_json, ',' ORDER BY ordinal) || ']'
            FROM numbered GROUP BY group_id, chunk_index
            """
        )

    def _reduction(self, index: int, kind: str) -> str:
        alias = f"s{self.summary_table_by_index[index]}"
        return f"{alias}.{_quote(f'{kind}_{index}')}"

    def _output_value(self, index: int) -> str:
        column = self.value_columns[index]
        candidate = self._reduction(index, "candidate")
        conflict = self._reduction(index, "conflict")
        fallback = f"CASE WHEN {candidate} IS NOT NULL THEN {candidate} ELSE p.{_quote(column)} END"
        if column not in self.preserve_first_columns:
            fallback = f"CASE WHEN {conflict} THEN NULL ELSE {fallback} END"
        return fallback

    def _group_key(self) -> str:
        identities = ", ".join(
            f"k{index} := {self._identity_expression(column)}"
            for index, column in enumerate(self.identity_columns)
        )
        return f"to_json(struct_pack({identities}))"

    def _valid_identity(self) -> str:
        if self._allow_blank:
            return "true"
        return " AND ".join(
            self._present(_quote(column), self.store.column_type(column))
            for column in self.identity_columns
        )

    def _identity_expression(self, column: str) -> str:
        expression = _quote(column)
        kind = self.store.column_type(column)
        if kind in {"FLOAT", "DOUBLE"}:
            expression = (
                f"CASE WHEN NOT isfinite({expression}) THEN NULL "
                f"WHEN {expression} = 0 THEN 0.0 ELSE {expression} END"
            )
        return self._safe_json(expression, kind)

    @staticmethod
    def _present(expression: str, kind: str) -> str:
        if kind == "VARCHAR":
            return f"{expression} IS NOT NULL AND {expression} != ''"
        if kind in {"FLOAT", "DOUBLE"}:
            return f"{expression} IS NOT NULL AND isfinite({expression})"
        return f"{expression} IS NOT NULL"

    def _equality_key(self, expression: str, kind: str) -> str:
        safe = self._safe_json(expression, kind)
        if kind in {"FLOAT", "DOUBLE"}:
            return f"CASE WHEN {expression} = 0 THEN '0' ELSE {safe} END"
        return safe

    @staticmethod
    def _safe_json(expression: str, kind: str) -> str:
        if kind.startswith("MAP("):
            return (
                "to_json(list_transform(map_entries("
                f"{expression}), entry -> struct_pack(key := entry.key, value := entry.value)))"
            )
        if kind.startswith("DECIMAL"):
            return f"to_json(cast({expression} AS VARCHAR))"
        if kind == "DATE":
            return f"to_json(strftime({expression}, '%Y-%m-%d'))"
        if kind.startswith("TIME") and not kind.startswith("TIMESTAMP"):
            return f"to_json(cast({expression} AS VARCHAR))"
        if kind == "TIMESTAMP WITH TIME ZONE":
            return (
                "to_json(replace(cast(timezone('UTC', "
                f"{expression}) AS VARCHAR), ' ', 'T') || '+00:00')"
            )
        if kind.startswith("TIMESTAMP"):
            return f"to_json(replace(cast({expression} AS VARCHAR), ' ', 'T'))"
        if kind == "BLOB":
            return f"to_json(cast({expression} AS VARCHAR))"
        return f"to_json({expression})"

    def _decode_safe_json(self, value: Any, column: str) -> Any:
        return _decode_arrow_json(value, self.store.column_arrow_type(column))


def _sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _decode_arrow_json(value: Any, arrow_type: Any) -> Any:
    """Restore the exact values produced by ``_json_safe`` over Arrow rows."""

    if value is None or arrow_type is None:
        return value
    import pyarrow as pa

    if pa.types.is_map(arrow_type):
        return [
            [
                _decode_arrow_json(entry["key"], arrow_type.key_type),
                _decode_arrow_json(entry["value"], arrow_type.item_type),
            ]
            for entry in value
        ]
    if pa.types.is_list(arrow_type) or pa.types.is_large_list(arrow_type):
        return [_decode_arrow_json(item, arrow_type.value_type) for item in value]
    if pa.types.is_fixed_size_list(arrow_type):
        return [_decode_arrow_json(item, arrow_type.value_type) for item in value]
    if pa.types.is_struct(arrow_type):
        return {
            field.name: _decode_arrow_json(value.get(field.name), field.type)
            for field in arrow_type
        }
    if pa.types.is_binary(arrow_type) or pa.types.is_large_binary(arrow_type):
        return _decode_duckdb_blob(value)
    if pa.types.is_time(arrow_type):
        return time.fromisoformat(value)
    if pa.types.is_timestamp(arrow_type):
        parsed = datetime.fromisoformat(value.replace(" ", "T"))
        if arrow_type.tz:
            zone = _arrow_timezone(arrow_type.tz)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            parsed = parsed.astimezone(zone)
        return parsed.isoformat()
    return value


def _arrow_timezone(name: str) -> tzinfo:
    if name == "UTC":
        return UTC
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        try:
            fixed_offset = datetime.fromisoformat(f"2000-01-01T00:00:00{name}").tzinfo
        except ValueError as exc:
            raise MappingValidationError(f"unsupported Arrow timezone: {name!r}") from exc
        if fixed_offset is None:
            raise MappingValidationError(f"unsupported Arrow timezone: {name!r}")
        return fixed_offset


def _decode_duckdb_blob(value: str) -> bytes:
    decoded = bytearray()
    index = 0
    while index < len(value):
        if value[index : index + 2] == "\\x" and index + 4 <= len(value):
            decoded.append(int(value[index + 2 : index + 4], 16))
            index += 4
            continue
        decoded.extend(value[index].encode("utf-8"))
        index += 1
    return bytes(decoded)


__all__ = ["native_aggregate_row_source"]
