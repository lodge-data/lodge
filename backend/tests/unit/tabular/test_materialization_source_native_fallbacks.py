"""Native source filtering and reduction failure boundaries."""

from __future__ import annotations

import pyarrow as pa
import pytest

from backend.core.tables.storage.row_scan import filter_arrow_table
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _dedupe_latest_per_identity,
)
from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionCapacityError,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.spillable_source import (
    ensure_spillable_source,
)
from backend.tests.unit.tabular.test_materialization_source_scan import (
    _stream,
    _validation,
    parquet_files,  # noqa: F401 - imported pytest fixture
)

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


def test_primitive_arrow_filter_never_calls_python_predicate() -> None:
    validation = _validation({"side": "OFFENSE", "season": "2020.0"})

    def fail_python_callback(_value):
        raise AssertionError("primitive Arrow equality must stay native")

    native_only = {
        column: type(predicate)(predicate.expected, fail_python_callback)
        for column, predicate in validation.row_predicates.items()
    }
    table = pa.table(
        {
            "side": [" offense ", "defense", "OFFENSE"],
            "season": [2020.0, 2020.0, 2021.0],
        }
    )

    assert filter_arrow_table(table, native_only).to_pylist() == [
        {"side": " offense ", "season": 2020.0}
    ]


def test_native_dedupe_capacity_refusal_fails_closed_before_python_hydration(  # noqa: F811
    parquet_files,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.modules.ontology.tabular_mapping.materialization.native_selection as native

    validation = _validation({"is_offense": True})
    stream = _stream(parquet_files, row_filter=validation.row_predicates)
    timings = StageTimings()
    source = RowSource.from_stream(
        stream,
        stage=lambda: "preparing_rows",
        progress_callback=None,
        suspend_progress=lambda: False,
        stage_timings=timings,
    )

    def refuse_capacity(*_args, **_kwargs):
        raise NativeReductionCapacityError("test capacity refusal")

    monkeypatch.setattr(native, "NativeReductionStore", refuse_capacity)
    with pytest.raises(NativeReductionCapacityError, match="bounded native capacity"):
        _dedupe_latest_per_identity(
            source,
            identity_columns=["team_id"],
            recency_column="recency",
        )
    assert timings.item_counts["runtime.native_latest_capacity_failure"] == 1


def test_no_arrow_latest_uses_bounded_spill_batches_for_high_cardinality() -> None:
    rows = [
        {"identity": f"entity-{index}", "recency": index, "value": index} for index in range(20_000)
    ]
    timings = StageTimings()
    source = RowSource.from_list(rows)
    source._arrow_columns_factory = None
    source._stage_timings = timings

    prepared = _dedupe_latest_per_identity(
        source,
        identity_columns=["identity"],
        recency_column="recency",
    )
    try:
        assert prepared.count == len(rows)
        assert list(prepared.iter_columns(["identity", "value"]))[:2] == [
            ("entity-0", 0),
            ("entity-1", 1),
        ]
    finally:
        prepared.close()
    assert timings.item_counts["runtime.native_latest.python_source_spill"] == len(rows)


def test_arrow_capability_admission_does_not_open_an_abandoned_reader() -> None:
    opened = 0

    def arrow_reader(_columns):
        nonlocal opened
        opened += 1
        return iter([pa.table({"identity": ["entity"]})])

    source = RowSource(
        count=1,
        columns=["identity"],
        factory=lambda: iter([{"identity": "entity"}]),
        columns_factory=lambda _columns: iter([("entity",)]),
        arrow_columns_factory=arrow_reader,
    )

    assert source.supports_arrow_columns
    assert (
        ensure_spillable_source(
            source,
            columns=["identity"],
            stage_name="native_latest",
        )
        is source
    )
    assert opened == 0


def test_native_latest_scans_wide_source_once_and_never_reads_positions() -> None:
    rows = [
        {
            "identity": f"entity-{index % 5}",
            "recency": index,
            "wide_payload": "x" * 10_000,
        }
        for index in range(20)
    ]
    scans: list[tuple[str, ...]] = []
    timings = StageTimings()

    def arrow_reader(columns):
        scans.append(tuple(columns))
        yield pa.table({column: [row[column] for row in rows] for column in columns})

    source = RowSource(
        count=len(rows),
        columns=tuple(rows[0]),
        factory=lambda: iter(rows),
        columns_factory=lambda columns: iter(
            tuple(row[column] for column in columns) for row in rows
        ),
        arrow_columns_factory=arrow_reader,
        take=lambda _positions: (_ for _ in ()).throw(
            AssertionError("native gather must not perform positional source reads")
        ),
        stage_timings=timings,
    )

    prepared = _dedupe_latest_per_identity(
        source,
        identity_columns=["identity"],
        recency_column="recency",
    )
    try:
        expected = [rows[index] for index in range(15, 20)]
        assert list(prepared) == expected
        assert list(prepared) == expected
    finally:
        prepared.close()

    assert scans.count(("identity", "recency")) == 2
    assert scans.count(("identity", "recency", "wide_payload")) == 1
    assert len(scans) == 3
    assert timings.calls["runtime.selected_rows_materialize_native"] == 1
    assert timings.calls["runtime.selected_rows_gather_native"] == 1
    assert timings.item_counts["runtime.selected_rows_gather_native"] == 5
    assert "runtime.source_position_read_and_python_decode" not in timings.calls
