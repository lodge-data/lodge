"""Wide native reductions exclude invalid observations without repeated source reads."""

from __future__ import annotations

import shutil
import uuid
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.core.tables.duckdb.arrow_stream import DataTableArrowStream
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow import (
    time_series_shadow_values,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_native import (
    NativeTimeSeriesShadowLookup,
)
from backend.tests.support.table_access import system_governor

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


@pytest.mark.parametrize("properties_per_reducer", [1, 4, 17])
def test_wide_native_folds_acquire_source_once_and_preserve_all_reducers(
    tmp_path, properties_per_reducer: int
) -> None:
    rows = [
        {"id": "a", "stamp": "2026-01-02", "value": "10"},
        {"id": "a", "stamp": "2026-01-02", "value": "20"},
        {"id": "a", "stamp": "2026-01-01", "value": None},
        {"id": "a", "stamp": "2026-01-03", "value": None},
        {"id": "a", "stamp": "", "value": "99"},
        {"id": "b", "stamp": "2026-01-03", "value": "junk"},
        {"id": "b", "stamp": "2026-01-04", "value": "NaN"},
        {"id": "c", "stamp": "2026-01-04", "value": None},
        {"id": "c", "stamp": None, "value": "7"},
        {"id": None, "stamp": "2026-01-04", "value": "7"},
    ]
    specs = [
        {
            "property": f"{func}_{index}",
            "value_column": "value",
            "timestamp_column": "stamp",
            "shadow": func,
        }
        for func in ("latest", "first", "mean", "sum", "min", "max", "count")
        for index in range(properties_per_reducer)
    ]
    table = pa.Table.from_pylist(rows)
    source = tmp_path / "source.parquet"
    pq.write_table(table, source)
    scratch = tmp_path / "pinned"
    scratch.mkdir()
    fetched = []

    def fetch(key, destination):
        fetched.append(key)
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    metrics = {}
    stream = DataTableArrowStream(
        governor=system_governor(),
        spilled=[],
        delete_positions={},
        schema=table.schema,
        column_names=table.column_names,
        live_row_count=len(rows),
        scratch_path=scratch,
        fetch_file=fetch,
        source_metrics=metrics,
        data_files=[
            SimpleNamespace(id=uuid.uuid4(), row_count=len(rows), parquet_object_key="one")
        ],
        cleanup=lambda: shutil.rmtree(scratch),
    )
    scans = []

    def projected(columns):
        scans.append(tuple(columns))
        yield from stream.iter_batches(columns=columns, max_batch_rows=2)

    source_rows = RowSource(
        count=len(rows),
        columns=table.column_names,
        factory=lambda: iter(rows),
        arrow_columns_factory=projected,
    )
    expected = time_series_shadow_values(
        time_series_properties=specs,
        rows=RowSource.from_list(rows),
        identity_columns=["id"],
        row_key_for=lambda row: row["id"],
    )
    lookup = None
    try:
        lookup = NativeTimeSeriesShadowLookup(
            time_series_properties=specs,
            rows=source_rows,
            identity_columns=["id"],
            row_key_for=lambda row: row["id"],
        )
        for keys in ({"a"}, {"b", "missing"}, {"a", "b"}):
            lookup.prefetch(keys)
            for key in keys:
                assert lookup.get(key) == expected.get(key)
            lookup.release_window()
        lookup.prefetch({"a", "c"})
        assert lookup.get("c") == {}  # An all-invalid count is absent, not zero.
        assert lookup.get("a")["first_0"] == "10"
        assert lookup.get("a")["latest_0"] == "20"
        assert fetched == ["one"]
        assert metrics["compressed_bytes_fetched"] == source.stat().st_size
        assert sum("value" in scan for scan in scans) == (len(specs) + 127) // 128
    finally:
        if lookup is not None:
            lookup.close()
        stream.request_cleanup()
    assert not scratch.exists()


def test_cancellation_after_reduction_cleans_owned_scratch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pathlib import Path

    rows = [{"id": "a", "stamp": 1, "value": 3}]
    table = pa.Table.from_pylist(rows)
    source = RowSource(
        count=1,
        columns=table.column_names,
        factory=lambda: iter(rows),
        arrow_columns_factory=lambda columns: iter([table.select(columns)]),
    )
    paths = []
    original = NativeTimeSeriesShadowLookup._reduce

    class Cancelled(Exception):
        pass

    def cancelled(self):
        original(self)
        paths.append(Path(self._store._scratch.name))
        raise Cancelled("cancelled after completed reduction")

    monkeypatch.setattr(NativeTimeSeriesShadowLookup, "_reduce", cancelled)
    with pytest.raises(Cancelled, match="completed reduction"):
        NativeTimeSeriesShadowLookup(
            time_series_properties=[
                {"property": name, "value_column": "value", "timestamp_column": "stamp"}
                for name in ("one", "two", "three")
            ],
            rows=source,
            identity_columns=["id"],
            row_key_for=lambda row: row["id"],
        )
    assert paths and all(not path.exists() for path in paths)


def test_null_mask_preserves_filtered_floating_point_reduction_order() -> None:
    import duckdb

    numbers = [1e16, 0.1, -1e16, 1e-100, None, -0.3, 7.5]
    rows = [
        {"id": str(i % 3), "stamp": None if i % 11 == 0 else i, "value": numbers[i % 7]}
        for i in range(4096)
    ]
    table = pa.Table.from_pylist(rows)
    functions = ("mean", "sum", "min", "max", "count")
    with duckdb.connect() as connection:
        connection.register("observations", table)
        projection = ", ".join(
            f"{function}(value) FILTER (WHERE stamp IS NOT NULL)" for function in functions
        )
        expected = {
            row[0]: dict(zip(functions, row[1:], strict=True))
            for row in connection.execute(
                f"SELECT id, {projection} FROM observations GROUP BY id"
            ).fetchall()
        }
    source = RowSource(
        count=len(rows),
        columns=table.column_names,
        factory=lambda: iter(rows),
        arrow_columns_factory=lambda columns: iter([table.select(columns)]),
    )
    lookup = NativeTimeSeriesShadowLookup(
        time_series_properties=[
            {
                "property": function,
                "value_column": "value",
                "timestamp_column": "stamp",
                "shadow": function,
            }
            for function in functions
        ],
        rows=source,
        identity_columns=["id"],
        row_key_for=lambda row: row["id"],
    )
    try:
        lookup.prefetch(set(expected))
        assert {key: lookup.get(key) for key in expected} == expected
    finally:
        lookup.close()
