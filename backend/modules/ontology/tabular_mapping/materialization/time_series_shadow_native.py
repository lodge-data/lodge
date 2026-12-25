"""Native, bounded reduction of scalar time-series shadows."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Any

from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionCapacityError,
    NativeReductionStore,
    is_duckdb_out_of_memory,
    quote,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    report_progress,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.shadow_expressions import (
    SHADOW_FUNCTIONS,
    identity_group_json,
    shadow_aggregate,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow import _order_key

_ORDINAL = "__lodge_prepare_ordinal"
_IDENTITY_GROUP = "__lodge_shadow_identity"
_KEY_PAGE_ROWS = 5_000
_PROPERTIES_PER_SHARD = 128
# The hash aggregate retains one state for every identity and every property
# in a shard.  A column-count-only limit still exhausted a 416 MiB grant when
# a source had hundreds of thousands of identities and string shadows.  This
# bound keeps the number of aggregate cells bounded by source cardinality;
# the reducer below can halve it again for unusually large values.
_MAX_AGGREGATE_CELLS = 2_000_000


class NativeTimeSeriesShadowLookup:
    """Fold Arrow batches in DuckDB and expose only one bounded entity window."""

    def __init__(
        self,
        *,
        time_series_properties: Sequence[dict[str, Any]],
        rows: RowSource,
        identity_columns: Sequence[str],
        row_key_for: Callable[[dict[str, Any]], str | None],
        store: NativeReductionStore | None = None,
        progress_callback: ProgressCallback | None = None,
    ) -> None:
        self._progress_callback = progress_callback
        self._properties = [dict(prop) for prop in time_series_properties]
        invalid = {
            str(prop.get("shadow") or "latest")
            for prop in self._properties
            if str(prop.get("shadow") or "latest") not in SHADOW_FUNCTIONS
        }
        if invalid:
            raise ValueError(f"unsupported time-series shadow functions: {sorted(invalid)}")
        self._identity_columns = list(identity_columns)
        stamp_columns = [str(prop["timestamp_column"]) for prop in self._properties]
        self._rows = rows
        properties_per_shard = _property_shard_width(rows.count)
        self._shards = [
            list(range(start, min(start + properties_per_shard, len(self._properties))))
            for start in range(0, len(self._properties), properties_per_shard)
        ]
        self._stamp_columns = list(dict.fromkeys(stamp_columns))
        self._ordered_stamps = {
            str(prop["timestamp_column"])
            for prop in self._properties
            if str(prop.get("shadow") or "latest") in {"first", "latest"}
        }
        self._stamp_key_index: dict[str, int] = {}
        started = start_stage()
        # The reduction consumes the Arrow reader directly. Materializing all
        # 121+ projected columns first would duplicate the widest part of the
        # source on scratch before the GROUP BY has discarded raw observations.
        self._owns_store = store is None
        self._store = store or NativeReductionStore(
            rows, self._stamp_columns, materialize=False, disk_backed=True
        )
        self._source_registered = store is None
        self._closed = False
        rows.record_runtime(
            "runtime.time_series_shadow_setup_native",
            started,
            items=rows.count,
        )
        self._window: dict[str, dict[str, Any]] = {}
        try:
            if store is not None:
                # The selection store has already released its source
                # registration; reuse its database and reservation for this
                # fold while keeping registration cleanup explicit.
                self._store.register_arrow_source(rows, self._stamp_columns)
                self._source_registered = True
            started = start_stage()
            stamp_count = self._build_timestamp_keys(rows)
            rows.record_runtime(
                "runtime.time_series_shadow_timestamp_keys_native",
                started,
                items=stamp_count,
            )
            started = start_stage()
            self._reduce()
            rows.record_runtime(
                "runtime.time_series_shadow_scan_reduce_native",
                started,
                items=rows.count,
            )
            started = start_stage()
            report_progress(progress_callback, "linking_time_series_values", 0, None)
            key_count = self._attach_row_keys(rows, row_key_for)
            rows.record_runtime(
                "runtime.time_series_shadow_identity_keys",
                started,
                items=key_count,
            )
            started = start_stage()
            report_progress(progress_callback, "finalizing_time_series_values", None, None)
            self._finalize()
            rows.record_runtime(
                "runtime.time_series_shadow_finalize_native",
                started,
                items=key_count,
            )
            self._store.execute("CHECKPOINT")
            self._store.recycle_connection()
        except BaseException as original:
            try:
                self._close_shadow_tables()
            except BaseException as cleanup_error:
                original.add_note(f"time-series shadow cleanup also failed: {cleanup_error!r}")
            if self._owns_store:
                try:
                    self._store.close()
                except BaseException as cleanup_error:
                    original.add_note(
                        f"time-series shadow store close also failed: {cleanup_error!r}"
                    )
            raise

    def _reduce(self) -> None:
        # Every shard sees the complete pinned observation sequence. Only its
        # value columns are decoded; the Arrow stream reuses acquired files.
        report_progress(
            self._progress_callback,
            "reducing_time_series_properties",
            0,
            len(self._properties),
        )
        shard_index = 0
        while shard_index < len(self._shards):
            indexes = self._shards[shard_index]
            columns = list(
                dict.fromkeys(
                    [
                        *self._identity_columns,
                        *(str(self._properties[index]["value_column"]) for index in indexes),
                        *(str(self._properties[index]["timestamp_column"]) for index in indexes),
                    ]
                )
            )
            self._store.register_arrow_source(self._rows, columns)
            self._source_registered = True
            started = start_stage()
            try:
                self._reduce_shard(shard_index, indexes)
                # Bound WAL plus spill alongside the retained selection database.
                self._store.execute("CHECKPOINT")
            except BaseException as error:
                if is_duckdb_out_of_memory(error) and len(indexes) > 1:
                    midpoint = len(indexes) // 2
                    self._shards[shard_index : shard_index + 1] = [
                        indexes[:midpoint],
                        indexes[midpoint:],
                    ]
                    self._rows.record_event(
                        "runtime.time_series_shadow_reduce_shard_split",
                        items=1,
                    )
                    continue
                self._rows.record_runtime(
                    "runtime.time_series_shadow_reduce_shard_failed_native",
                    started,
                    items=0,
                )
                if isinstance(error, NativeReductionCapacityError):
                    self._rows.record_event(
                        "runtime.time_series_shadow_capacity_shard_number",
                        items=shard_index + 1,
                    )
                    self._rows.record_event(
                        "runtime.time_series_shadow_capacity_shard_count",
                        items=len(self._shards),
                    )
                    for name, value in error.diagnostics.items():
                        self._rows.record_event(
                            f"runtime.time_series_shadow_capacity_{name}",
                            items=value,
                        )
                    raise NativeReductionCapacityError(
                        f"{error}; time-series reduction shard "
                        f"{shard_index + 1}/{len(self._shards)}",
                        **error.diagnostics,
                        shard_number=shard_index + 1,
                        shard_count=len(self._shards),
                    ) from error
                raise
            self._rows.record_runtime(
                "runtime.time_series_shadow_reduce_shard_native",
                started,
                items=self._rows.count,
            )
            report_progress(
                self._progress_callback,
                "reducing_time_series_properties",
                indexes[-1] + 1,
                len(self._properties),
            )
            shard_index += 1
        for key_index in self._stamp_key_index.values():
            self._store.execute(f"DROP TABLE lodge_shadow_stamp_key_{key_index}")

    def _reduce_shard(self, shard_index: int, indexes: list[int]) -> None:
        store = self._store
        table = f"lodge_shadow_reduced_{shard_index}"
        # A failed CREATE TABLE can leave a catalog entry behind (for example
        # when the grant is exhausted during finalization).  Retrying a
        # halved shard must start from an empty target.
        store.execute(f"DROP TABLE IF EXISTS {quote(table)}")
        identity_values = [
            identity_group_json(f"s.{quote(column)}", store.column_type(column))
            for column in self._identity_columns
        ]
        identity_group = "to_json(list_value(" + ", ".join(identity_values) + "))"
        identities = ", ".join(
            f"first({quote(column)} ORDER BY {quote(_ORDINAL)}) AS {quote(column)}"
            for column in self._identity_columns
        )
        reductions: list[str] = []
        for index in indexes:
            prop = self._properties[index]
            value_column = str(prop["value_column"])
            stamp_column = str(prop["timestamp_column"])
            value = quote(value_column)
            stamp = quote(stamp_column)
            value_kind = store.column_type(value_column)
            stamp_kind = store.column_type(stamp_column)
            expression = shadow_aggregate(
                str(prop.get("shadow") or "latest"),
                value=value,
                value_kind=value_kind,
                stamp=stamp,
                stamp_kind=stamp_kind,
                ordinal=quote(_ORDINAL),
                stamp_key_index=self._stamp_key_index.get(stamp_column),
            )
            reductions.append(f"{expression} AS p{index}")
        projection = ", ".join([*([identities] if shard_index == 0 else []), *reductions])
        ordered_stamps = {
            str(self._properties[index]["timestamp_column"])
            for index in indexes
            if str(self._properties[index].get("shadow") or "latest") in {"first", "latest"}
        }
        joins: list[str] = []
        stamp_keys: list[str] = []
        for column, key_index in self._stamp_key_index.items():
            if column not in ordered_stamps:
                continue
            alias = f"stamp_key_{key_index}"
            joins.append(
                f"LEFT JOIN lodge_shadow_stamp_key_{key_index} {alias} "
                f"ON s.{quote(column)} = {alias}.stamp"
            )
            stamp_keys.extend(
                (
                    f"{alias}.stamp_rank AS {quote(f'__lodge_stamp_rank_{key_index}')}",
                    f"{alias}.stamp_number AS {quote(f'__lodge_stamp_number_{key_index}')}",
                    f"{alias}.stamp_text AS {quote(f'__lodge_stamp_text_{key_index}')}",
                )
            )
        helpers = "" if not stamp_keys else ", " + ", ".join(stamp_keys)
        try:
            store.execute(
                f"""
                CREATE TABLE {table} AS
                WITH normalized AS (
                    SELECT {identity_group} AS {quote(_IDENTITY_GROUP)}, s.*{helpers}
                    FROM lodge_source s
                    {" ".join(joins)}
                )
                SELECT {quote(_IDENTITY_GROUP)}, {projection}
                FROM normalized
                GROUP BY {quote(_IDENTITY_GROUP)}
                """
            )
        finally:
            store.release_registered_source()
            self._source_registered = False
        store.execute(f"CREATE UNIQUE INDEX {table}_identity ON {table} ({quote(_IDENTITY_GROUP)})")

    def _build_timestamp_keys(self, rows: RowSource) -> int:
        """Evaluate Python's permissive text timestamp order once per distinct stamp."""

        import pyarrow as pa

        store = self._store
        text_columns = [
            column
            for column in self._stamp_columns
            if column in self._ordered_stamps and store.column_type(column) == "VARCHAR"
        ]
        if not text_columns:
            store.release_registered_source()
            self._source_registered = False
            return 0
        report_progress(self._progress_callback, "ordering_time_series_timestamps", 0, None)
        selected = ", ".join(quote(column) for column in text_columns)
        store.execute(
            f"CREATE TABLE lodge_shadow_stamp_source AS SELECT {selected} FROM lodge_source"
        )
        store.release_registered_source()
        self._source_registered = False
        total = 0
        for index, column in enumerate(text_columns):
            self._stamp_key_index[column] = index
            raw_table = f"lodge_shadow_stamp_raw_{index}"
            key_table = f"lodge_shadow_stamp_key_{index}"
            store.execute(
                f"CREATE TABLE {raw_table} AS SELECT DISTINCT {quote(column)} AS stamp "
                f"FROM lodge_shadow_stamp_source WHERE {quote(column)} IS NOT NULL "
                f"AND {quote(column)} != ''"
            )
            store.execute(
                f"CREATE TABLE {key_table} "
                "(stamp VARCHAR, stamp_rank SMALLINT, stamp_number DOUBLE, stamp_text VARCHAR)"
            )
            reader_connection = store.additional_connection()
            try:
                cursor = store.execute(
                    f"SELECT stamp FROM {raw_table} ORDER BY stamp",
                    connection=reader_connection,
                )
                for batch in cursor.to_arrow_reader(batch_size=_KEY_PAGE_ROWS):
                    rows.probe()
                    stamps = [str(value) for value in batch.column(0).to_pylist()]
                    keys = [_order_key(value) for value in stamps]
                    incoming = pa.table(
                        {
                            "stamp": stamps,
                            "stamp_rank": [key[0] for key in keys],
                            "stamp_number": [key[1] for key in keys],
                            "stamp_text": [key[2] for key in keys],
                        }
                    )
                    store.connection.register("incoming_stamp_keys", incoming)
                    try:
                        store.execute(f"INSERT INTO {key_table} SELECT * FROM incoming_stamp_keys")
                    finally:
                        store.connection.unregister("incoming_stamp_keys")
                    total += len(stamps)
                    report_progress(
                        self._progress_callback,
                        "ordering_time_series_timestamps",
                        total,
                        None,
                    )
            finally:
                store.close_connection(reader_connection)
            store.execute(f"CREATE UNIQUE INDEX {key_table}_stamp ON {key_table}(stamp)")
            store.execute(f"DROP TABLE {raw_table}")
        store.execute("DROP TABLE lodge_shadow_stamp_source")
        return total

    def _attach_row_keys(
        self,
        rows: RowSource,
        row_key_for: Callable[[dict[str, Any]], str | None],
    ) -> int:
        import pyarrow as pa

        store = self._store
        store.execute(
            f"CREATE TABLE lodge_shadow_keys ({quote(_IDENTITY_GROUP)} VARCHAR, row_key VARCHAR)"
        )
        selected = ", ".join(
            [quote(_IDENTITY_GROUP), *(quote(column) for column in self._identity_columns)]
        )
        reader_connection = store.additional_connection()
        attached = 0
        try:
            cursor = store.execute(
                f"SELECT {selected} FROM lodge_shadow_reduced_0 ORDER BY {quote(_IDENTITY_GROUP)}",
                connection=reader_connection,
            )
            for batch in cursor.to_arrow_reader(batch_size=_KEY_PAGE_ROWS):
                rows.probe()
                group_ids: list[str] = []
                row_keys: list[str] = []
                for values in batch.to_pylist():
                    group_id = str(values.pop(_IDENTITY_GROUP))
                    row_key = row_key_for(values)
                    if row_key is not None:
                        group_ids.append(group_id)
                        row_keys.append(row_key)
                if not group_ids:
                    continue
                incoming = pa.table({_IDENTITY_GROUP: group_ids, "row_key": row_keys})
                store.connection.register("incoming_shadow_keys", incoming)
                try:
                    store.execute(
                        "INSERT INTO lodge_shadow_keys SELECT * FROM incoming_shadow_keys"
                    )
                finally:
                    store.connection.unregister("incoming_shadow_keys")
                attached += len(group_ids)
                report_progress(
                    self._progress_callback,
                    "linking_time_series_values",
                    attached,
                    None,
                )
        finally:
            store.close_connection(reader_connection)
        return attached

    def _finalize(self) -> None:
        store = self._store
        store.execute("CREATE UNIQUE INDEX lodge_shadow_keys_row_key ON lodge_shadow_keys(row_key)")

    def prefetch(self, row_keys: set[str]) -> None:
        self._window.clear()
        if not row_keys:
            return
        placeholders = ", ".join("?" for _key in row_keys)
        for shard_index, indexes in enumerate(self._shards):
            properties = ", ".join(f"r.p{index}" for index in indexes)
            result = self._store.execute(
                f"SELECT k.row_key, {properties} FROM lodge_shadow_keys k "
                f"JOIN lodge_shadow_reduced_{shard_index} r "
                f"USING ({quote(_IDENTITY_GROUP)}) "
                f"WHERE k.row_key IN ({placeholders})",
                sorted(row_keys),
            ).fetchall()
            for row in result:
                values = self._window.setdefault(str(row[0]), {})
                for offset, index in enumerate(indexes, start=1):
                    prop = self._properties[index]
                    value = row[offset]
                    if value is None:
                        continue
                    function = str(prop.get("shadow") or "latest")
                    decoded = json.loads(value) if function in {"latest", "first"} else value
                    if decoded is not None:
                        values[str(prop["property"])] = decoded

    def get(self, row_key: str) -> dict[str, Any] | None:
        return self._window.get(row_key)

    def release_window(self) -> None:
        self._window.clear()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._window.clear()
        if self._owns_store:
            try:
                self._close_shadow_tables()
            finally:
                self._store.close()
        else:
            self._close_shadow_tables()

    def _close_shadow_tables(self) -> None:
        """Release this lookup's tables without closing a borrowed store."""

        if self._source_registered:
            self._store.release_registered_source()
            self._source_registered = False
        for table in (
            *(f"lodge_shadow_reduced_{index}" for index in range(len(self._shards))),
            "lodge_shadow_keys",
            "lodge_shadow_stamp_source",
            *(f"lodge_shadow_stamp_raw_{index}" for index in self._stamp_key_index.values()),
            *(f"lodge_shadow_stamp_key_{index}" for index in self._stamp_key_index.values()),
        ):
            self._store.execute(f"DROP TABLE IF EXISTS {quote(table)}")


def _property_shard_width(row_count: int) -> int:
    return min(_PROPERTIES_PER_SHARD, max(1, _MAX_AGGREGATE_CELLS // max(row_count, 1)))


__all__ = ["NativeTimeSeriesShadowLookup"]
