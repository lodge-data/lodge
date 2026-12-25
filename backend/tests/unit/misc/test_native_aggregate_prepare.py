"""Native aggregate preparation semantics and resource contracts."""

from __future__ import annotations

import math
from datetime import date
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pytest

from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.materialization.aggregate import (
    AGGREGATE_OBSERVED_VALUES,
    aggregate_row_source,
    aggregate_rows_per_identity,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings
from backend.modules.ontology.tabular_mapping.materialization.resource_budget import (
    MaterializationResourceBudget,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.tests.support.materialization_native_helpers import native_source as _native_source
from backend.tests.unit.tabular.test_materialization_source_scan import (
    _canon,
    _dict_rows,
    _stream,
    _validation,
)
from backend.tests.unit.tabular.test_materialization_source_scan import (
    parquet_files as _parquet_files_fixture,
)

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


@pytest.fixture
def native_parquet_files(tmp_path):
    return _parquet_files_fixture.__wrapped__(tmp_path)


@pytest.mark.parametrize("allow_blank", [False, True])
def test_native_aggregate_matches_python_over_filtered_arrow(
    native_parquet_files, allow_blank
) -> None:
    validation = _validation({"side": "offense"})
    stream = _stream(native_parquet_files, row_filter=validation.row_predicates)
    raw = _dict_rows(stream)
    expected = aggregate_rows_per_identity(
        raw,
        identity_columns=["team_id", "season"],
        allow_blank_identity_values=allow_blank,
        preserve_first_columns={"note"},
    )
    source = RowSource.from_stream(
        stream,
        stage=lambda: "preparing_rows",
        progress_callback=None,
        suspend_progress=lambda: False,
    )
    native = aggregate_row_source(
        source,
        identity_columns=["team_id", "season"],
        allow_blank_identity_values=allow_blank,
        preserve_first_columns={"note"},
    )
    try:
        assert _canon(list(native)) == _canon(expected)
        assert _canon(list(native)) == _canon(expected), "scratch source must be re-readable"
    finally:
        native.close()


def test_no_arrow_aggregate_uses_spill_batches_for_high_cardinality() -> None:
    rows = [
        {"identity": f"entity-{index}", "value": index}
        for index in range(20_000)
    ]
    timings = StageTimings()
    source = RowSource.from_list(rows)
    source._arrow_columns_factory = None
    source._stage_timings = timings

    prepared = aggregate_row_source(
        source,
        identity_columns=["identity"],
        allow_blank_identity_values=False,
    )
    try:
        assert prepared.count == len(rows)
        assert list(prepared.iter_columns(["identity", "value"]))[:2] == [
            ("entity-0", 0),
            ("entity-1", 1),
        ]
    finally:
        prepared.close()
    assert timings.item_counts["runtime.native_aggregate.python_source_spill"] == len(rows)


def test_native_aggregate_preserves_blank_nan_signed_zero_and_observation_order() -> None:
    table = pa.table(
        {
            "identity": ["a"] * 6 + ["b", "b"],
            "value": [math.nan, -0.0, 0.0, 1.0, 0.0, 2.0, None, 4.0],
            "label": ["", "first", "first", "later", "first", "later", None, "x"],
        }
    )
    rows = table.to_pylist()
    expected = aggregate_rows_per_identity(
        rows,
        identity_columns=["identity"],
        allow_blank_identity_values=False,
        preserve_first_columns={"label"},
    )
    native = aggregate_row_source(
        _native_source(table),
        identity_columns=["identity"],
        allow_blank_identity_values=False,
        preserve_first_columns={"label"},
    )
    try:
        assert _canon(list(native)) == _canon(expected)
    finally:
        native.close()


def test_native_aggregate_partitioned_values_match_python() -> None:
    table = pa.table(
        {
            "identity": ["b", "a", "b", "a"],
            **{f"value_{index}": [index, index, index + 1, index] for index in range(10)},
        }
    )
    expected = aggregate_rows_per_identity(
        table.to_pylist(),
        identity_columns=["identity"],
        allow_blank_identity_values=False,
    )
    native = aggregate_row_source(
        _native_source(table),
        identity_columns=["identity"],
        allow_blank_identity_values=False,
    )
    try:
        assert _canon(list(native)) == _canon(expected)
    finally:
        native.close()


@pytest.mark.parametrize(
    ("identities", "allow_blank"),
    [(["c", "a", "b"], False), ([None, "", "b"], True)],
)
def test_native_aggregate_unique_fast_path_preserves_source_order_and_values(
    identities, allow_blank
) -> None:
    table = pa.table({"identity": identities, "value": [3, 1, 2]})
    source = _native_source(table)
    prepared = aggregate_row_source(
        source,
        identity_columns=["identity"],
        allow_blank_identity_values=allow_blank,
    )
    assert prepared is source
    assert list(prepared) == table.to_pylist()


def test_native_aggregate_records_byte_aware_admission() -> None:
    table = pa.table({"identity": ["a", "a"], "value": [1, 2]})
    timings = StageTimings()
    source = _native_source(table)
    source._stage_timings = timings
    prepared = aggregate_row_source(
        source,
        identity_columns=["identity"],
        allow_blank_identity_values=False,
    )
    try:
        assert prepared._close is not None
        prefix = "runtime.aggregate_selection.native_byte_admitted"
        assert timings.item_counts[f"{prefix}.estimated_bytes"] == table.nbytes
        assert f"{prefix}.worker_limit_bytes" in timings
        assert f"{prefix}.current_rss_bytes" in timings
    finally:
        prepared.close()


def _budget(*, admitted_bytes: int) -> MaterializationResourceBudget:
    return MaterializationResourceBudget(
        configured_worker_limit_bytes=admitted_bytes + (2 << 30),
        detected_cgroup_limit_bytes=None,
        current_cgroup_usage_bytes=None,
        worker_limit_bytes=admitted_bytes + (2 << 30),
        reserve_bytes=1 << 30,
        concurrent_jobs=1,
        current_rss_bytes=1 << 30,
        per_job_limit_bytes=admitted_bytes,
        process_headroom_bytes=admitted_bytes,
    )


def test_native_aggregate_does_not_fast_path_invalid_blank_identity() -> None:
    table = pa.table({"identity": ["a", None, "b"], "value": [1, 2, 3]})
    source = _native_source(table)
    prepared = aggregate_row_source(
        source,
        identity_columns=["identity"],
        allow_blank_identity_values=False,
    )
    try:
        assert prepared is not source
        assert _canon(list(prepared)) == _canon(
            aggregate_rows_per_identity(
                table.to_pylist(),
                identity_columns=["identity"],
                allow_blank_identity_values=False,
            )
        )
    finally:
        prepared.close()


def test_native_aggregate_normalizes_signed_zero_identity() -> None:
    table = pa.table(
        {
            "identity": pa.array([-0.0, 0.0], pa.float64()),
            "value": ["first", "second"],
        }
    )
    expected = aggregate_rows_per_identity(
        table.to_pylist(),
        identity_columns=["identity"],
        allow_blank_identity_values=False,
    )
    native = aggregate_row_source(
        _native_source(table),
        identity_columns=["identity"],
        allow_blank_identity_values=False,
    )
    try:
        assert _canon(list(native)) == _canon(expected)
    finally:
        native.close()


@pytest.mark.parametrize("allow_blank", [False, True])
def test_native_aggregate_matches_json_safe_identity_and_nested_value_semantics(
    allow_blank,
) -> None:
    table = pa.table(
        {
            "identity": pa.array([math.nan, math.nan, None, 1.0], pa.float64()),
            "day": pa.array([date(2024, 1, 1), date(2024, 1, 2), None, date(2024, 1, 4)]),
            "amount": pa.array(
                [Decimal("1.20"), Decimal("2.30"), None, Decimal("4.00")],
                pa.decimal128(8, 2),
            ),
            "tags": pa.array([["a"], ["b"], None, []], pa.list_(pa.string())),
        }
    )
    rows = table.to_pylist()
    expected = aggregate_rows_per_identity(
        rows,
        identity_columns=["identity"],
        allow_blank_identity_values=allow_blank,
    )
    native = aggregate_row_source(
        _native_source(table),
        identity_columns=["identity"],
        allow_blank_identity_values=allow_blank,
    )
    try:
        assert _canon(list(native)) == _canon(expected)
    finally:
        native.close()


def test_native_aggregate_preserves_map_struct_and_list_semantics() -> None:
    table = pa.table(
        {
            "identity": ["a", "a"],
            "mapped": pa.array(
                [[("b", 2), ("a", 1)], [("a", 1), ("b", 2)]],
                pa.map_(pa.string(), pa.int64()),
            ),
            "structured": pa.array(
                [{"left": 1, "right": "x"}, {"left": 1, "right": "x"}],
                pa.struct([("left", pa.int64()), ("right", pa.string())]),
            ),
            "listed": pa.array([[1, 2], [2, 1]], pa.list_(pa.int64())),
        }
    )
    expected = aggregate_rows_per_identity(
        table.to_pylist(),
        identity_columns=["identity"],
        allow_blank_identity_values=False,
    )
    native = aggregate_row_source(
        _native_source(table),
        identity_columns=["identity"],
        allow_blank_identity_values=False,
    )
    try:
        assert _canon(list(native)) == _canon(expected)
    finally:
        native.close()


def test_native_aggregate_reuses_output_for_projection_take_and_repeated_passes() -> None:
    table = pa.table({"identity": ["b", "a", "b", "a"], "value": [1, 2, 3, 2], "wide": ["x"] * 4})
    native = aggregate_row_source(
        _native_source(table),
        identity_columns=["identity"],
        allow_blank_identity_values=False,
    )
    expected = aggregate_rows_per_identity(
        table.to_pylist(),
        identity_columns=["identity"],
        allow_blank_identity_values=False,
    )
    try:
        assert _canon(list(native)) == _canon(expected)
        assert _canon(list(native)) == _canon(expected)
        assert list(native.iter_columns(["identity"])) == [("b",), ("a",)]
        assert _canon(native.take_rows([1])) == _canon([expected[1]])
    finally:
        native.close()


def test_native_aggregate_attributes_output_materialization_projection_and_decode() -> None:
    table = pa.table({"identity": ["a", "a"], "value": [1, 2]})
    timings: dict[str, float] = {}
    source = RowSource(
        count=table.num_rows,
        columns=table.column_names,
        factory=lambda: iter(table.to_pylist()),
        arrow_columns_factory=lambda columns: iter([table.select(columns)]),
        take=lambda positions: table.take(positions).to_pylist(),
        stage_timings=timings,
    )
    native = aggregate_row_source(
        source,
        identity_columns=["identity"],
        allow_blank_identity_values=False,
    )
    try:
        list(native)
        list(native.iter_columns(["identity"]))
    finally:
        native.close()
    assert timings["runtime.aggregate_output_materialize"] >= 0
    assert timings["runtime.aggregate_output_read_native"] >= 0
    assert timings["runtime.aggregate_output_projection_native"] >= 0
    assert timings["runtime.aggregate_observed_lookup_and_json_decode"] >= 0


def test_native_aggregate_handles_conflict_output_above_chunk_limit_and_cleans_scratch(
    tmp_path, monkeypatch
) -> None:
    from backend.modules.ontology.tabular_mapping.materialization import native_store

    created: list[Path] = []
    real_temporary_directory = native_store.tempfile.TemporaryDirectory

    def _temporary_directory(*args, **kwargs):
        scratch = real_temporary_directory(*args, dir=tmp_path, **kwargs)
        created.append(Path(scratch.name))
        return scratch

    monkeypatch.setattr(native_store.tempfile, "TemporaryDirectory", _temporary_directory)
    values = [f"{index}:" + ("x" * 1024 * 1024) for index in range(9)]
    table = pa.table({"identity": ["one"] * len(values), "value": values})
    native = aggregate_row_source(
        _native_source(table),
        identity_columns=["identity"],
        allow_blank_identity_values=False,
    )
    try:
        result = list(native)
        assert result[0][AGGREGATE_OBSERVED_VALUES]["value"] == values
    finally:
        native.close()
    assert created and all(not path.exists() for path in created)


def test_native_aggregate_rejects_conflict_output_above_supported_limit_and_cleans(
    tmp_path, monkeypatch
) -> None:
    from backend.modules.ontology.tabular_mapping.materialization import (
        native_aggregate,
        native_store,
    )

    created: list[Path] = []
    real_temporary_directory = native_store.tempfile.TemporaryDirectory

    def _temporary_directory(*args, **kwargs):
        scratch = real_temporary_directory(*args, dir=tmp_path, **kwargs)
        created.append(Path(scratch.name))
        return scratch

    monkeypatch.setattr(native_store.tempfile, "TemporaryDirectory", _temporary_directory)
    monkeypatch.setattr(native_aggregate, "_MAX_OBSERVED_BYTES_PER_ROW", 1_024)
    table = pa.table({"identity": ["one", "one"], "value": ["x" * 700, "y" * 700]})
    with pytest.raises(MappingValidationError, match="supported per-entity limit"):
        aggregate_row_source(
            _native_source(table),
            identity_columns=["identity"],
            allow_blank_identity_values=False,
        )
    assert created and all(not path.exists() for path in created)
