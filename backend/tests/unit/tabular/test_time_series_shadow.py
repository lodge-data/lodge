"""The shadow reduction folds each property per identity over every row."""

import math
from types import SimpleNamespace

import pytest

from backend.modules.ontology.tabular_mapping.materialization.native_selection import (
    native_latest_row_source,
)
from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionInputError,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow import (
    time_series_shadow_values as _shadow_values,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_native import (
    NativeTimeSeriesShadowLookup,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_store import (
    PREPARED_TIME_SERIES_SHADOWS,
    build_time_series_shadow_lookup,
    time_series_shadows_for_row,
)

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")

SPECS = [
    {"property": "price", "value_column": "price", "timestamp_column": "ts"},
    {"property": "grade", "value_column": "grade", "timestamp_column": "year"},
]


def _key(row):
    return row.get("coin")


def time_series_shadow_values(*, time_series_properties, rows, row_key_for):
    return _shadow_values(
        time_series_properties=time_series_properties,
        rows=RowSource.from_list(rows),
        identity_columns=["coin"],
        row_key_for=row_key_for,
    )


def test_embedded_prepared_shadow_is_exact_and_does_not_query_transient_lookup() -> None:
    class UnexpectedLookup:
        def prefetch(self, _row_keys: set[str]) -> None:
            raise AssertionError("not used")

        def get(self, _row_key: str) -> dict[str, object] | None:
            raise AssertionError("durable prepared shadow must bypass transient lookup")

        def release_window(self) -> None:
            raise AssertionError("not used")

        def close(self) -> None:
            raise AssertionError("not used")

    assert time_series_shadows_for_row(
        {PREPARED_TIME_SERIES_SHADOWS: {"price": 2.5, "count": 3}},
        row_key="entity",
        lookup=UnexpectedLookup(),
        trust_prepared=True,
    ) == {"price": 2.5, "count": 3}


def test_malformed_embedded_prepared_shadow_fails_closed() -> None:
    with pytest.raises(RuntimeError, match="must be an object"):
        time_series_shadows_for_row(
            {PREPARED_TIME_SERIES_SHADOWS: ["not", "an", "object"]},
            row_key="entity",
            lookup=None,
            trust_prepared=True,
        )


def test_latest_per_property_with_independent_timestamp_columns() -> None:
    rows = [
        {"coin": "btc", "ts": "2026-05-08T10:00:00", "price": 1.0, "year": 2020, "grade": "b"},
        {"coin": "btc", "ts": "2026-05-08T11:00:00", "price": 2.0, "year": 2019, "grade": "a"},
        {"coin": "eth", "ts": "2026-05-08T09:00:00", "price": 9.0, "year": 2021, "grade": "c"},
    ]
    latest = time_series_shadow_values(time_series_properties=SPECS, rows=rows, row_key_for=_key)
    assert latest == {
        "btc": {"price": 2.0, "grade": "b"},
        "eth": {"price": 9.0, "grade": "c"},
    }


def test_blank_values_blank_stamps_and_unkeyed_rows_contribute_nothing() -> None:
    rows = [
        {"coin": "btc", "ts": "2026-01-01T00:00:00", "price": None, "year": 2020, "grade": ""},
        {"coin": None, "ts": "2026-01-02T00:00:00", "price": 5.0, "year": 2021, "grade": "a"},
        {"coin": "btc", "ts": "", "price": 7.0, "year": None, "grade": "b"},
    ]
    assert (
        time_series_shadow_values(time_series_properties=SPECS, rows=rows, row_key_for=_key) == {}
    )


def test_mixed_timestamp_shapes_do_not_raise_and_bare_years_order() -> None:
    rows = [
        {"coin": "btc", "ts": 2013, "price": 1.0, "year": "2013", "grade": "so"},
        {"coin": "btc", "ts": 2015, "price": 3.0, "year": "2015", "grade": "sr"},
        {"coin": "btc", "ts": "not-a-date", "price": 99.0, "year": 2014, "grade": "jr"},
    ]
    latest = time_series_shadow_values(time_series_properties=SPECS, rows=rows, row_key_for=_key)
    # Unparseable stamps ("not-a-date", "N/A") LOSE the latest race rather
    # than raising mid-scan or winning it; bare years order numerically.
    assert latest["btc"]["grade"] == "sr"
    assert latest["btc"]["price"] == 3.0


def test_no_specs_short_circuits() -> None:
    assert (
        time_series_shadow_values(time_series_properties=[], rows=[{"coin": "x"}], row_key_for=_key)
        == {}
    )


def test_shadow_functions_fold_every_observation() -> None:
    specs = [
        {"property": "pts_avg", "value_column": "pts", "timestamp_column": "ts", "shadow": "mean"},
        {"property": "pts_total", "value_column": "pts", "timestamp_column": "ts", "shadow": "sum"},
        {"property": "pts_high", "value_column": "pts", "timestamp_column": "ts", "shadow": "max"},
        {"property": "pts_low", "value_column": "pts", "timestamp_column": "ts", "shadow": "min"},
        {"property": "games", "value_column": "pts", "timestamp_column": "ts", "shadow": "count"},
        {"property": "debut", "value_column": "pts", "timestamp_column": "ts", "shadow": "first"},
        {"property": "last", "value_column": "pts", "timestamp_column": "ts"},
    ]
    rows = [
        {"coin": "p1", "ts": "2025-01-04", "pts": 10},
        {"coin": "p1", "ts": "2025-01-09", "pts": "20"},
        {"coin": "p1", "ts": "2025-01-02", "pts": 3.0},
        {"coin": "p1", "ts": "2025-01-11", "pts": "n/a"},
        {"coin": "p2", "ts": "2025-01-04", "pts": 7},
    ]
    shadows = time_series_shadow_values(time_series_properties=specs, rows=rows, row_key_for=_key)
    assert shadows["p1"] == {
        "pts_avg": 11.0,
        "pts_total": 33.0,
        "pts_high": 20.0,
        "pts_low": 3.0,
        "games": 4,
        "debut": 3.0,
        "last": "n/a",
    }
    assert shadows["p2"]["pts_avg"] == 7.0


def test_numeric_shadow_over_only_junk_is_absent() -> None:
    specs = [{"property": "avg", "value_column": "v", "timestamp_column": "ts", "shadow": "mean"}]
    rows = [{"coin": "p1", "ts": "2025-01-04", "v": "n/a"}]
    assert time_series_shadow_values(time_series_properties=specs, rows=rows, row_key_for=_key) == {
        "p1": {}
    }


def test_non_finite_and_overflowing_cells_stay_out_of_numeric_shadows() -> None:
    specs = [
        {"property": "avg", "value_column": "v", "timestamp_column": "ts", "shadow": "mean"},
        {"property": "n", "value_column": "v", "timestamp_column": "ts", "shadow": "count"},
    ]
    rows = [
        {"coin": "p1", "ts": "2025-01-01", "v": "nan"},
        {"coin": "p1", "ts": "2025-01-02", "v": "inf"},
        {"coin": "p1", "ts": "2025-01-03", "v": "1e400"},
        {"coin": "p1", "ts": "2025-01-04", "v": "9" * 5000},
        {"coin": "p1", "ts": "2025-01-05", "v": "4"},
    ]
    shadows = time_series_shadow_values(time_series_properties=specs, rows=rows, row_key_for=_key)
    assert shadows["p1"] == {"avg": 4.0, "n": 5}


def test_shadow_scan_probes_cancellation_without_retaining_identity_cache() -> None:
    """Key caches are only a bounded locality optimization, never run state."""
    rows = [{"coin": f"coin-{index}", "ts": index, "v": index} for index in range(5_001)]
    probes = 0

    def probe() -> None:
        nonlocal probes
        probes += 1

    source = RowSource(
        count=len(rows),
        factory=lambda: iter(rows),
        columns=["coin", "ts", "v"],
        columns_factory=lambda columns: iter(
            tuple(row[column] for column in columns) for row in rows
        ),
        probe=probe,
    )
    shadows = _shadow_values(
        time_series_properties=[{"property": "v", "value_column": "v", "timestamp_column": "ts"}],
        rows=source,
        identity_columns=["coin"],
        row_key_for=_key,
    )
    assert len(shadows) == len(rows)
    # The initial probe and the probe at the second 5,000-row boundary prove
    # cancellation remains observable during this pre-write pass.
    assert probes == 2


def test_shadow_scan_stops_at_probe_failure() -> None:
    rows = [{"coin": f"coin-{index}", "ts": index, "v": index} for index in range(5_001)]
    probes = 0

    def probe() -> None:
        nonlocal probes
        probes += 1
        if probes == 2:
            raise RuntimeError("cancelled")

    source = RowSource(
        count=len(rows),
        factory=lambda: iter(rows),
        columns=["coin", "ts", "v"],
        columns_factory=lambda columns: iter(
            tuple(row[column] for column in columns) for row in rows
        ),
        probe=probe,
    )
    with pytest.raises(RuntimeError, match="cancelled"):
        _shadow_values(
            time_series_properties=[
                {"property": "v", "value_column": "v", "timestamp_column": "ts"}
            ],
            rows=source,
            identity_columns=["coin"],
            row_key_for=_key,
        )
    assert probes == 2


def test_no_arrow_time_series_mixed_values_fail_closed_before_partial_output() -> None:
    specs = [
        {"property": "latest", "value_column": "v", "timestamp_column": "ts"},
        {"property": "first", "value_column": "v", "timestamp_column": "ts", "shadow": "first"},
        {"property": "mean", "value_column": "v", "timestamp_column": "ts", "shadow": "mean"},
        {"property": "sum", "value_column": "v", "timestamp_column": "ts", "shadow": "sum"},
        {"property": "min", "value_column": "v", "timestamp_column": "ts", "shadow": "min"},
        {"property": "max", "value_column": "v", "timestamp_column": "ts", "shadow": "max"},
        {"property": "count", "value_column": "v", "timestamp_column": "ts", "shadow": "count"},
    ]
    rows = [{"coin": "p1", "ts": "2025-01-04", "v": index} for index in range(4_096)]
    rows.extend(
        [
            {"coin": "p1", "ts": "2025-01-09", "v": 20},
            {"coin": "p1", "ts": "2025-01-09", "v": "n/a"},
        ]
    )
    source = RowSource.from_list(rows)
    source._arrow_columns_factory = None
    with pytest.raises(NativeReductionInputError, match="common typed representation"):
        build_time_series_shadow_lookup(
            time_series_properties=specs,
            rows=source,
            identity_columns=["coin"],
            row_key_for=_key,
            spill=True,
        )


def test_spill_shadow_scan_probes_each_ingest_batch() -> None:
    rows = [{"coin": f"coin-{index}", "ts": index, "v": index} for index in range(5_001)]
    probes = 0

    def probe() -> None:
        nonlocal probes
        probes += 1

    source = RowSource(
        count=len(rows),
        factory=lambda: iter(rows),
        columns=["coin", "ts", "v"],
        columns_factory=lambda columns: iter(
            tuple(row[column] for column in columns) for row in rows
        ),
        probe=probe,
    )
    lookup = build_time_series_shadow_lookup(
        time_series_properties=[{"property": "v", "value_column": "v", "timestamp_column": "ts"}],
        rows=source,
        identity_columns=["coin"],
        row_key_for=_key,
        spill=True,
    )
    try:
        assert probes >= 2
    finally:
        lookup.close()
        lookup.close()


def test_no_arrow_time_series_uses_native_disk_lookup_for_high_cardinality() -> None:
    rows = [{"coin": f"coin-{index}", "ts": index, "v": index} for index in range(20_000)]
    source = RowSource.from_list(rows)
    source._arrow_columns_factory = None
    lookup = build_time_series_shadow_lookup(
        time_series_properties=[{"property": "v", "value_column": "v", "timestamp_column": "ts"}],
        rows=source,
        identity_columns=["coin"],
        row_key_for=_key,
        spill=False,
    )
    try:
        assert isinstance(lookup, NativeTimeSeriesShadowLookup)
        lookup.prefetch({"coin-19999"})
        assert lookup.get("coin-19999") == {"v": 19_999}
    finally:
        lookup.close()


def test_time_series_capacity_refusal_records_failure_telemetry(monkeypatch) -> None:
    from backend.modules.ontology.tabular_mapping.materialization import (
        time_series_shadow_native,
    )
    from backend.modules.ontology.tabular_mapping.materialization.native_store import (
        NativeReductionCapacityError,
    )

    timings = StageTimings()
    source = RowSource.from_list([{"coin": "p1", "ts": 1, "v": 1}])
    source._stage_timings = timings

    def refuse_capacity(*_args, **_kwargs):
        raise NativeReductionCapacityError("test capacity refusal")

    monkeypatch.setattr(time_series_shadow_native, "NativeReductionStore", refuse_capacity)
    with pytest.raises(NativeReductionCapacityError, match="bounded native capacity"):
        build_time_series_shadow_lookup(
            time_series_properties=[
                {"property": "v", "value_column": "v", "timestamp_column": "ts"}
            ],
            rows=source,
            identity_columns=["coin"],
            row_key_for=_key,
            spill=True,
        )
    assert timings.item_counts["runtime.time_series_shadow_capacity_failure"] == 1


def test_no_arrow_time_series_probes_and_propagates_cancellation() -> None:
    class Cancelled(RuntimeError):
        pass

    probes = 0

    def probe() -> None:
        nonlocal probes
        probes += 1
        if probes >= 2:
            raise Cancelled("cancel requested")

    rows = [{"coin": f"coin-{index}", "ts": index, "v": index} for index in range(20_000)]
    source = RowSource(
        count=len(rows),
        columns=["coin", "ts", "v"],
        factory=lambda: iter(rows),
        columns_factory=lambda columns: iter(
            tuple(row[column] for column in columns) for row in rows
        ),
        probe=probe,
    )
    with pytest.raises(Cancelled, match="cancel requested"):
        build_time_series_shadow_lookup(
            time_series_properties=[
                {"property": "v", "value_column": "v", "timestamp_column": "ts"}
            ],
            rows=source,
            identity_columns=["coin"],
            row_key_for=_key,
            spill=False,
        )
    assert probes >= 2


def test_spill_backed_shadow_lookup_rejects_unvalidated_sql_function() -> None:
    source = RowSource.from_list([{"coin": "p1", "ts": "2025-01-04", "v": 10}])

    with pytest.raises(ValueError, match="unsupported time-series shadow functions"):
        build_time_series_shadow_lookup(
            time_series_properties=[
                {
                    "property": "unsafe",
                    "value_column": "v",
                    "timestamp_column": "ts",
                    "shadow": "sum) FROM observations; DROP TABLE observations; --",
                }
            ],
            rows=source,
            identity_columns=["coin"],
            row_key_for=_key,
            spill=True,
        )


def _arrow_source(rows: list[dict], timings: StageTimings | None = None) -> RowSource:
    import pyarrow as pa

    table = pa.Table.from_pylist(rows)
    return RowSource(
        count=table.num_rows,
        columns=table.column_names,
        factory=lambda: iter(table.to_pylist()),
        columns_factory=lambda _columns: (_ for _ in ()).throw(
            AssertionError("native shadow folding decoded Python rows")
        ),
        arrow_columns_factory=lambda columns: iter([table.select(columns)]),
        stage_timings=timings,
    )


def test_native_shadow_matches_all_reducers_without_row_level_python() -> None:
    specs = [
        {"property": "latest", "value_column": "v", "timestamp_column": "ts"},
        {"property": "first", "value_column": "v", "timestamp_column": "ts", "shadow": "first"},
        {"property": "mean", "value_column": "v", "timestamp_column": "ts", "shadow": "mean"},
        {"property": "sum", "value_column": "v", "timestamp_column": "ts", "shadow": "sum"},
        {"property": "min", "value_column": "v", "timestamp_column": "ts", "shadow": "min"},
        {"property": "max", "value_column": "v", "timestamp_column": "ts", "shadow": "max"},
        {"property": "count", "value_column": "v", "timestamp_column": "ts", "shadow": "count"},
    ]
    rows = [
        {"coin": "p1", "ts": "2025-01-04", "v": "10"},
        {"coin": "p2", "ts": "2025-01-03", "v": "7"},
        {"coin": "p1", "ts": "2025-01-09", "v": "20"},
        {"coin": "p1", "ts": "2025-01-02", "v": "3"},
        {"coin": "p1", "ts": "2025-01-09", "v": "n/a"},
    ]
    expected = _shadow_values(
        time_series_properties=specs,
        rows=RowSource.from_list(rows),
        identity_columns=["coin"],
        row_key_for=_key,
    )
    lookup = build_time_series_shadow_lookup(
        time_series_properties=specs,
        rows=_arrow_source(rows),
        identity_columns=["coin"],
        row_key_for=_key,
        spill=True,
    )
    try:
        assert isinstance(lookup, NativeTimeSeriesShadowLookup)
        lookup.prefetch({"p1", "p2"})
        assert lookup.get("p1") == expected["p1"]
        assert lookup.get("p2") == expected["p2"]
    finally:
        lookup.close()


def test_native_shadow_reuses_selection_store_without_closing_selected_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import shutil

    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=64 * 1024**3, used=0, free=64 * 1024**3),
    )
    rows = [
        {"identity": "p1", "stamp": 1, "value": 10},
        {"identity": "p1", "stamp": 2, "value": 20},
        {"identity": "p2", "stamp": 1, "value": 30},
    ]
    selected = native_latest_row_source(
        _arrow_source(rows), identity_columns=["identity"], recency_column=None
    )
    assert selected is not None and selected.native_store is not None
    lookup = build_time_series_shadow_lookup(
        time_series_properties=[
            {"property": "latest", "value_column": "value", "timestamp_column": "stamp"}
        ],
        rows=_arrow_source(rows),
        identity_columns=["identity"],
        row_key_for=lambda row: str(row["identity"]),
        spill=True,
        native_store=selected.native_store,
    )
    try:
        lookup.prefetch({"p1", "p2"})
        assert lookup.get("p1") == {"latest": 20}
        lookup.close()
        lookup.close()
        assert list(selected) == [
            {"identity": "p1", "stamp": 1, "value": 10},
            {"identity": "p2", "stamp": 1, "value": 30},
        ]
    finally:
        selected.close()


def test_native_shadow_failure_cleans_borrowed_tables_not_selection_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import shutil

    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=64 * 1024**3, used=0, free=64 * 1024**3),
    )
    rows = [
        {"identity": "p1", "stamp": 1, "value": 10},
        {"identity": "p2", "stamp": 1, "value": 20},
    ]
    selected = native_latest_row_source(
        _arrow_source(rows), identity_columns=["identity"], recency_column=None
    )
    assert selected is not None and selected.native_store is not None

    original_reduce = NativeTimeSeriesShadowLookup._reduce

    def fail_after_reduce(lookup: NativeTimeSeriesShadowLookup) -> None:
        original_reduce(lookup)
        raise RuntimeError("shadow reduction failed")

    monkeypatch.setattr(NativeTimeSeriesShadowLookup, "_reduce", fail_after_reduce)
    with pytest.raises(RuntimeError, match="shadow reduction failed"):
        build_time_series_shadow_lookup(
            time_series_properties=[
                {"property": "latest", "value_column": "value", "timestamp_column": "stamp"}
            ],
            rows=_arrow_source(rows),
            identity_columns=["identity"],
            row_key_for=lambda row: str(row["identity"]),
            spill=True,
            native_store=selected.native_store,
        )
    try:
        tables = selected.native_store.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_name LIKE 'lodge_shadow%' OR table_name = 'shadows'"
        ).fetchall()
        assert tables == []
        assert list(selected) == rows
    finally:
        selected.close()


def test_native_shadow_cost_scales_with_identities_not_property_cells() -> None:
    row_count = 6_000
    identity_count = 100
    property_count = 121
    rows = [
        {
            "identity": f"entity-{index % identity_count}",
            "gamedate": f"2026-01-{index % 28 + 1:02d}",
            **{f"v{prop}": index + prop for prop in range(property_count)},
        }
        for index in range(row_count)
    ]
    specs = [
        {
            "property": f"p{prop}",
            "value_column": f"v{prop}",
            "timestamp_column": "gamedate",
        }
        for prop in range(property_count)
    ]
    key_calls = 0

    def row_key(row: dict[str, object]) -> str:
        nonlocal key_calls
        key_calls += 1
        return str(row["identity"])

    timings = StageTimings()
    lookup = build_time_series_shadow_lookup(
        time_series_properties=specs,
        rows=_arrow_source(rows, timings),
        identity_columns=["identity"],
        row_key_for=row_key,
        spill=True,
    )
    try:
        assert key_calls == identity_count
        lookup.prefetch({"entity-0"})
        assert len(lookup.get("entity-0") or {}) == property_count
        assert {
            "runtime.time_series_shadow_setup_native",
            "runtime.time_series_shadow_timestamp_keys_native",
            "runtime.time_series_shadow_scan_reduce_native",
            "runtime.time_series_shadow_identity_keys",
            "runtime.time_series_shadow_finalize_native",
        } <= timings.keys()
    finally:
        lookup.close()


def test_native_shadow_pages_every_distinct_identity_key() -> None:
    rows = [
        {"identity": f"entity-{index}", "gamedate": "2026-01-01", "v": index}
        for index in range(5_001)
    ]
    key_calls = 0

    def row_key(row: dict[str, object]) -> str:
        nonlocal key_calls
        key_calls += 1
        return str(row["identity"])

    lookup = build_time_series_shadow_lookup(
        time_series_properties=[
            {"property": "v", "value_column": "v", "timestamp_column": "gamedate"}
        ],
        rows=_arrow_source(rows),
        identity_columns=["identity"],
        row_key_for=row_key,
        spill=True,
    )
    try:
        assert key_calls == len(rows)
        lookup.prefetch({"entity-5000"})
        assert lookup.get("entity-5000") == {"v": 5_000}
    finally:
        lookup.close()


def test_native_shadow_preserves_python_float_identity_grouping() -> None:
    rows = [
        {"identity": -0.0, "gamedate": 1, "v": "first"},
        {"identity": 0.0, "gamedate": 2, "v": "latest"},
        {"identity": float("nan"), "gamedate": 1, "v": "old-nan"},
        {"identity": float("nan"), "gamedate": 2, "v": "new-nan"},
    ]

    def row_key(row: dict[str, object]) -> str:
        identity = float(row["identity"])
        if math.isnan(identity):
            return "nan"
        return "negative-zero" if math.copysign(1, identity) < 0 else "positive-zero"

    lookup = build_time_series_shadow_lookup(
        time_series_properties=[
            {"property": "v", "value_column": "v", "timestamp_column": "gamedate"}
        ],
        rows=_arrow_source(rows),
        identity_columns=["identity"],
        row_key_for=row_key,
        spill=True,
    )
    try:
        lookup.prefetch({"negative-zero", "positive-zero", "nan"})
        assert lookup.get("negative-zero") == {"v": "latest"}
        assert lookup.get("positive-zero") is None
        assert lookup.get("nan") == {"v": "new-nan"}
    finally:
        lookup.close()


def test_native_shadow_reuses_exact_python_order_for_distinct_text_timestamps() -> None:
    stamps = (
        "2025-01-01|2025-01-01T12:34:56|2025-01-01T12:34:56Z|"
        "2025-01-01T12:34:56+05:00|2015| 2015 |not-a-date|１２３|-2015|12:34:56|2025-W01-1"
    ).split("|")
    rows = [{"identity": "entity", "stamp": stamp, "value": stamp} for stamp in stamps]
    specs = [
        {"property": "latest", "value_column": "value", "timestamp_column": "stamp"},
        {
            "property": "first",
            "value_column": "value",
            "timestamp_column": "stamp",
            "shadow": "first",
        },
    ]
    expected = _shadow_values(
        time_series_properties=specs,
        rows=RowSource.from_list(rows),
        identity_columns=["identity"],
        row_key_for=lambda row: str(row["identity"]),
    )
    lookup = build_time_series_shadow_lookup(
        time_series_properties=specs,
        rows=_arrow_source(rows),
        identity_columns=["identity"],
        row_key_for=lambda row: str(row["identity"]),
        spill=True,
    )
    try:
        lookup.prefetch({"entity"})
        assert lookup.get("entity") == expected["entity"]
    finally:
        lookup.close()
