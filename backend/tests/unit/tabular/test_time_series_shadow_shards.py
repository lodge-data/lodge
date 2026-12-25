"""Wide property folds retain every observation under bounded aggregate width."""

from __future__ import annotations

from pathlib import Path

import pyarrow as pa
import pytest

from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionCapacityError,
    NativeReductionStore,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_native import (
    NativeTimeSeriesShadowLookup,
    _property_shard_width,
)

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


def _fixture(properties=555):
    specs = [
        {"property": f"p{i}", "value_column": f"v{i}", "timestamp_column": "stamp",
         "shadow": "mean" if i >= 25 else "latest"}
        for i in range(properties)
    ]
    records = [
        {"id": identity, "stamp": stamp, **{f"v{i}": value + i for i in range(properties)}}
        for identity, stamp, value in (
            ("a", "2026-01-02", 1), ("b", "2026-01-01", 4),
            ("a", "2026-01-02", 5), ("a", "", 1000),
        )
    ]
    table = pa.Table.from_pylist(records)
    scans = []

    def arrow(columns):
        scans.append(tuple(columns))
        yield from table.select(columns).to_batches(max_chunksize=1)

    timings = StageTimings()
    source = RowSource(
        count=len(records), columns=table.column_names, factory=lambda: iter(records),
        arrow_columns_factory=arrow, stage_timings=timings,
    )
    return specs, source, scans, timings


def test_property_shard_width_accounts_for_identity_cardinality():
    assert _property_shard_width(4) == 128
    assert _property_shard_width(250_779) == 7


def test_555_properties_have_bounded_tables_and_exact_complete_values():
    specs, source, scans, timings = _fixture()
    key_calls = []
    lookup = NativeTimeSeriesShadowLookup(
        time_series_properties=specs, rows=source, identity_columns=["id"],
        row_key_for=lambda row: key_calls.append(row["id"]) or row["id"],
    )
    try:
        assert sorted(key_calls) == ["a", "b"]
        assert len(lookup._shards) == 5
        for index in range(5):
            fields = lookup._store.execute(f"DESCRIBE lodge_shadow_reduced_{index}").fetchall()
            assert sum(str(field[0]).startswith("p") for field in fields) <= 128
        assert not lookup._store.execute(
            "SELECT table_name FROM information_schema.views WHERE table_name='shadows'"
        ).fetchall()
        for selected in ({"a"}, {"b", "missing"}, {"a", "b"}):
            lookup.prefetch(selected)
            for identity in selected - {"missing"}:
                base = 4 if identity == "b" else None
                assert lookup.get(identity) == {
                    f"p{i}": (base if base is not None else (5 if i < 25 else 3)) + i
                    for i in range(555)
                }
            assert lookup.get("missing") is None
        assert all(sum(column.startswith("v") for column in scan) <= 128 for scan in scans)
        assert all(sum(f"v{i}" in scan for scan in scans) == 1 for i in range(555))
        assert timings.calls["runtime.time_series_shadow_reduce_shard_native"] == 5
    finally:
        scratch = Path(lookup._store._scratch.name)
        lookup.close()
    assert not scratch.exists()


def test_unordered_reducers_do_not_build_timestamp_order_keys(monkeypatch):
    specs, source, _, _ = _fixture(33)
    for spec in specs:
        spec["shadow"] = "mean"
    statements = []
    original = NativeReductionStore.execute

    def execute(self, statement, *args, **kwargs):
        statements.append(statement)
        return original(self, statement, *args, **kwargs)

    monkeypatch.setattr(NativeReductionStore, "execute", execute)
    lookup = NativeTimeSeriesShadowLookup(
        time_series_properties=specs, rows=source, identity_columns=["id"],
        row_key_for=lambda row: row["id"],
    )
    try:
        lookup.prefetch({"a"})
        assert lookup.get("a") == {f"p{i}": 3 + i for i in range(33)}
        assert not any("CREATE TABLE lodge_shadow_stamp_" in sql for sql in statements)
    finally:
        lookup.close()


def test_duckdb_oom_splits_a_shard_and_retries_without_losing_properties(monkeypatch):
    specs, source, _, _ = _fixture(3)
    original = NativeTimeSeriesShadowLookup._reduce_shard
    attempts = []

    class OutOfMemoryException(RuntimeError):
        pass

    def reduce(self, shard_index, indexes):
        attempts.append(tuple(indexes))
        if len(attempts) == 1:
            self._store.release_registered_source()
            self._source_registered = False
            raise OutOfMemoryException("failed to pin block: Out of Memory Error")
        original(self, shard_index, indexes)

    monkeypatch.setattr(NativeTimeSeriesShadowLookup, "_reduce_shard", reduce)
    lookup = NativeTimeSeriesShadowLookup(
        time_series_properties=specs,
        rows=source,
        identity_columns=["id"],
        row_key_for=lambda row: row["id"],
    )
    try:
        lookup.prefetch({"a"})
        assert lookup.get("a") == {f"p{i}": 5 + i for i in range(3)}
        assert attempts == [(0, 1, 2), (0,), (1, 2)]
    finally:
        lookup.close()


def test_failed_second_shard_preserves_capacity_metrics_and_cleans(monkeypatch):
    specs, source, _, timings = _fixture(257)
    original = NativeReductionStore.execute
    paths = []
    checkpoints = 0

    def execute(self, statement, *args, **kwargs):
        nonlocal checkpoints
        if statement == "CHECKPOINT":
            checkpoints += 1
            if checkpoints == 2:
                paths.append(Path(self._scratch.name))
                raise NativeReductionCapacityError(
                    "bounded capacity", used_bytes=101, limit_bytes=100,
                )
        return original(self, statement, *args, **kwargs)

    monkeypatch.setattr(NativeReductionStore, "execute", execute)
    from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_store import (
        build_time_series_shadow_lookup,
    )

    with pytest.raises(NativeReductionCapacityError, match="bounded native capacity") as error:
        build_time_series_shadow_lookup(
            time_series_properties=specs, rows=source, identity_columns=["id"],
            row_key_for=lambda row: row["id"], spill=True,
        )
    assert "time-series reduction shard 2/3" in str(error.value)
    assert error.value.diagnostics["shard_number"] == 2
    assert timings.calls["runtime.time_series_shadow_reduce_shard_native"] == 1
    assert timings.item_counts["runtime.time_series_shadow_reduce_shard_failed_native"] == 0
    assert timings.item_counts["runtime.time_series_shadow_capacity_used_bytes"] == 101
    assert timings.item_counts["runtime.time_series_shadow_capacity_shard_number"] == 2
    assert timings.item_counts["runtime.time_series_shadow_capacity_shard_count"] == 3
    assert paths and all(not path.exists() for path in paths)


def test_cancellation_between_shards_keeps_borrowed_selection_usable(monkeypatch):
    specs, source, _, timings = _fixture(257)
    store = NativeReductionStore(source, ["id"], materialize=False, disk_backed=True)
    store.release_registered_source()
    store.execute("CREATE TABLE retained_selection AS SELECT 'kept' AS value")
    original = NativeTimeSeriesShadowLookup._reduce_shard

    class Cancelled(RuntimeError):
        pass

    def reduce(self, index, properties):
        if index == 1:
            raise Cancelled("operator cancelled")
        original(self, index, properties)

    monkeypatch.setattr(NativeTimeSeriesShadowLookup, "_reduce_shard", reduce)
    try:
        with pytest.raises(Cancelled, match="operator cancelled"):
            NativeTimeSeriesShadowLookup(
                time_series_properties=specs, rows=source, identity_columns=["id"],
                row_key_for=lambda row: row["id"], store=store,
            )
        assert store.execute("SELECT value FROM retained_selection").fetchall() == [("kept",)]
        assert not store.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_name LIKE 'lodge_shadow%'"
        ).fetchall()
        assert timings.calls["runtime.time_series_shadow_reduce_shard_native"] == 1
        assert not any("capacity" in key for key in timings)
    finally:
        store.close()
