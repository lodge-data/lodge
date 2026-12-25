"""Row-source progress, cancellation-probe, and stage-attribution contracts."""

from __future__ import annotations

import pyarrow as pa
import pytest

from backend.core.tables.storage.tiered_read import TieredRowStream
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.tests.support.materialization_native_helpers import native_source as _native_source
from backend.tests.unit.tabular.test_materialization_source_scan import (
    _stream,
)
from backend.tests.unit.tabular.test_materialization_source_scan import (
    parquet_files as _parquet_files_fixture,
)

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


@pytest.fixture
def native_parquet_files(tmp_path):
    return _parquet_files_fixture.__wrapped__(tmp_path)


def test_row_source_reports_each_pass_under_its_own_stage() -> None:
    reports: list[tuple[str, int | None, int | None]] = []
    rows = [{"id": index} for index in range(7)]
    stream = TieredRowStream(
        columns=["id"], source="transaction", row_count=7, iter_batches=lambda: iter([rows])
    )
    stage = {"value": "preparing_rows"}
    silent = {"value": False}
    source = RowSource.from_stream(
        stream,
        stage=lambda: stage["value"],
        progress_callback=lambda name, done, total: reports.append((name, done, total)),
        suspend_progress=lambda: silent["value"],
    )
    assert source.count == 7
    assert list(source) == rows
    stage["value"] = "folding_time_series_values"
    assert list(source.iter_columns(["id"])) == [(index,) for index in range(7)]
    assert source.take_rows([6, 0, 6]) == [rows[6], rows[0], rows[6]]
    silent["value"] = True
    assert list(source) == rows
    assert reports == [
        ("preparing_rows", 0, 7),
        ("preparing_rows", 7, 7),
        ("folding_time_series_values", 0, 7),
        ("folding_time_series_values", 7, 7),
    ]


def test_row_source_resume_uses_storage_offset_without_decoding_prefix() -> None:
    rows = [{"id": index} for index in range(10)]
    offsets: list[int] = []

    def batches(*, row_offset: int = 0):
        offsets.append(row_offset)
        yield rows[row_offset:]

    stream = TieredRowStream(
        columns=["id"],
        source="transaction",
        row_count=len(rows),
        iter_batches=batches,
        iter_batches_from=lambda offset: batches(row_offset=offset),
    )
    source = RowSource.from_stream(
        stream,
        stage=lambda: "resume",
        progress_callback=None,
        suspend_progress=lambda: True,
    )
    assert [row["id"] for row in source.iter_from(7)] == [7, 8, 9]
    assert offsets == [7]


def test_progress_probes_keep_their_cadence_across_rejected_batches(
    native_parquet_files,
) -> None:
    """Every report is a cancellation probe. A filter that rejects most of a
    table must not stretch the gap between probes: the cadence is counted in
    source batches, and the scan hands over the batches it emptied."""
    reports: list[tuple[str, int | None, int | None]] = []
    stream = _stream(
        native_parquet_files,
        row_filter={"team_id": lambda value: False},
        batch_rows=1,
    )
    source = RowSource.from_stream(
        stream,
        stage=lambda: "preparing_rows",
        progress_callback=lambda name, done, total: reports.append((name, done, total)),
        suspend_progress=lambda: False,
    )
    assert list(source) == []
    live_rows = stream.row_count or 0
    assert live_rows == 11
    # Eleven single-row source batches: a probe at the start, after batches 5
    # and 10, and at the end -- with zero rows ever reaching the consumer.
    assert reports == [("preparing_rows", 0, 11)] * 3 + [("preparing_rows", 11, 11)]
    reports.clear()
    assert [values for values in source.iter_columns(["team_id"])] == []
    assert len(reports) == 4


def test_selected_all_rows_aliases_source_and_close_remains_idempotent() -> None:
    closes: list[bool] = []
    table = pa.table({"id": [1, 2, 3]})
    source = RowSource(
        count=3,
        columns=["id"],
        factory=lambda: iter(table.to_pylist()),
        arrow_columns_factory=lambda columns: iter([table.select(columns)]),
        close=lambda: closes.append(True),
    )

    selected = RowSource.from_positions(source, [0, 1, 2])
    assert selected is source
    selected.close()
    source.close()
    assert closes == [True]


def test_native_latest_rows_are_reusable_projected_and_distinctly_closed() -> None:
    from backend.modules.ontology.tabular_mapping.materialization.keys import (
        _dedupe_latest_per_identity,
    )

    table = pa.table(
        {
            "id": list(range(2_050)),
            "wide": [f"wide-{index}" for index in range(2_050)],
            "mapped": pa.array(
                [[("b", 2), ("a", 1)]] * 2_050,
                type=pa.map_(pa.string(), pa.int64()),
            ),
        }
    )
    source_closes: list[bool] = []
    source = _native_source(table)
    source._close = lambda: source_closes.append(True)
    positions = list(range(2_050))
    selected = _dedupe_latest_per_identity(source, identity_columns=["id"], recency_column=None)
    assert selected is not source
    assert list(selected.iter_columns(["id"])) == [(position,) for position in positions]
    first_pass = list(selected)
    assert [row["id"] for row in first_pass] == positions
    assert first_pass[0]["mapped"] == [("b", 2), ("a", 1)]
    assert [row["id"] for row in selected] == positions
    assert selected.take_rows([len(positions) - 1, 0]) == [
        {
            "id": positions[-1],
            "wide": f"wide-{positions[-1]}",
            "mapped": [("b", 2), ("a", 1)],
        },
        {
            "id": positions[0],
            "wide": f"wide-{positions[0]}",
            "mapped": [("b", 2), ("a", 1)],
        },
    ]
    selected.close()
    selected.close()
    assert source_closes == []
    source.close()
    assert source_closes == [True]


@pytest.mark.parametrize("suspended", [False, True])
def test_consumer_progress_scope_survives_derived_source_probes_and_restores(suspended):
    reports = []
    stream = TieredRowStream(
        columns=["id"],
        source="transaction",
        row_count=2,
        iter_batches=lambda: iter([[{"id": 1}, {"id": 2}]]),
    )
    source = RowSource.from_stream(
        stream,
        stage=lambda: "old_stage",
        progress_callback=lambda *args: reports.append(args),
        suspend_progress=lambda: suspended,
    )
    selected = RowSource.from_positions(source, [0])
    with selected.progress_scope(lambda *args: reports.append(args)) as progress:
        progress("saving_relationship_observations", 5000, None)
        source.probe()
        selected.probe()
        list(source)
        assert all(item == ("saving_relationship_observations", 5000, None) for item in reports)
    source.probe()
    assert reports[-1] == ("old_stage", None, 2)
