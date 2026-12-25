"""Native shadow progress reports property work without losing source cancellation."""

import pyarrow as pa
import pytest

from backend.core.tables.storage.tiered_read import TieredRowStream
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_store import (
    build_time_series_shadow_lookup,
)

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


def _source(callback):
    records = [{"id": "a", "stamp": 1, "value": 2}, {"id": "a", "stamp": 2, "value": 4}]
    table = pa.Table.from_pylist(records)
    stream = TieredRowStream(
        columns=table.column_names,
        source="transaction",
        row_count=len(records),
        iter_batches=lambda: iter([records]),
        iter_arrow_columns=lambda columns: iter(table.select(columns).to_batches()),
    )
    return RowSource.from_stream(
        stream,
        stage=lambda: "preparing_rows",
        progress_callback=callback,
        suspend_progress=lambda: False,
    )


def _specs():
    return [
        {
            "property": f"p{i}",
            "value_column": "value",
            "timestamp_column": "stamp",
            "shadow": "mean",
        }
        for i in range(257)
    ]


def test_native_property_progress_survives_source_scans_and_restores_afterward():
    reports = []
    def callback(*values):
        reports.append(values)
    source = _source(callback)
    lookup = build_time_series_shadow_lookup(
        time_series_properties=_specs(),
        rows=source,
        identity_columns=["id"],
        row_key_for=lambda row: row["id"],
        spill=True,
        progress_callback=callback,
    )
    try:
        property_reports = [
            report for report in reports if report[0] == "reducing_time_series_properties"
        ]
        assert {report[1] for report in property_reports} == {0, 128, 256, 257}
        assert all(report[2] == 257 for report in property_reports)
        assert [report[1] for report in property_reports] == sorted(
            report[1] for report in property_reports
        )
        start = next(
            i for i, report in enumerate(reports) if report[0] == "reducing_time_series_properties"
        )
        assert all(report[0] != "preparing_rows" for report in reports[start:])
        assert reports[-1] == ("finalizing_time_series_values", None, None)
        lookup.prefetch({"a"})
        assert lookup.get("a") == {f"p{i}": 3 for i in range(257)}
        source.probe()
        assert reports[-1] == ("preparing_rows", None, 2)
    finally:
        lookup.close()
        source.close()


def test_progress_cancellation_between_shards_restores_source_scope():
    reports = []

    class Cancelled(Exception):
        pass

    def callback(stage, current, total):
        reports.append((stage, current, total))
        if stage == "reducing_time_series_properties" and current == 128:
            raise Cancelled("cancel requested")

    source = _source(callback)
    with pytest.raises(Cancelled, match="cancel requested"):
        build_time_series_shadow_lookup(
            time_series_properties=_specs(),
            rows=source,
            identity_columns=["id"],
            row_key_for=lambda row: row["id"],
            spill=True,
            progress_callback=callback,
        )
    assert not any(report[1] in {256, 257} for report in reports)
    source.probe()
    assert reports[-1] == ("preparing_rows", None, 2)
    source.close()
