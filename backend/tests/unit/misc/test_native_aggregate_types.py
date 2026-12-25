"""Exact Python-oracle parity for Arrow values in native aggregation."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import pyarrow as pa
import pytest

from backend.modules.ontology.tabular_mapping.materialization.aggregate import (
    aggregate_row_source,
    aggregate_rows_per_identity,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.tests.support.materialization_native_helpers import native_source
from backend.tests.unit.tabular.test_materialization_source_scan import _canon

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


@pytest.mark.parametrize(
    ("arrow_type", "values"),
    [
        (pa.string(), ["alpha", "beta", None]),
        (pa.int64(), [1, 2, None]),
        (pa.bool_(), [True, False, None]),
        (pa.float64(), [1.25, 2.5, None]),
        (pa.float64(), [float("nan"), float("inf"), float("-inf")]),
        (pa.decimal128(20, 4), [Decimal("1.2500"), Decimal("2.5000"), None]),
        (pa.date32(), [date(2025, 1, 2), date(2025, 2, 3), None]),
        (pa.time64("us"), [time(1, 2, 3, 4), time(5, 6, 7, 8), None]),
        (
            pa.timestamp("us"),
            [datetime(2025, 1, 2, 3, 4, 5, 6), datetime(2025, 2, 3, 4, 5, 6, 7), None],
        ),
        (
            pa.timestamp("us", tz="UTC"),
            [
                datetime(2025, 1, 2, 3, 4, 5, 6, tzinfo=UTC),
                datetime(2025, 2, 3, 4, 5, 6, 7, tzinfo=UTC),
                None,
            ],
        ),
        (
            pa.timestamp("us", tz="America/Chicago"),
            [
                datetime(2025, 1, 2, 3, 4, 5, 6, tzinfo=ZoneInfo("America/Chicago")),
                datetime(2025, 7, 3, 4, 5, 6, 7, tzinfo=ZoneInfo("America/Chicago")),
                None,
            ],
        ),
        (
            pa.timestamp("us", tz="+05:30"),
            [
                datetime(2025, 1, 2, 3, 4, 5, 6, tzinfo=timezone(timedelta(hours=5.5))),
                datetime(2025, 7, 3, 4, 5, 6, 7, tzinfo=timezone(timedelta(hours=5.5))),
                None,
            ],
        ),
        (pa.binary(), [b"\x00\xff", b"binary\x00evidence", None]),
        (pa.list_(pa.int64()), [[1, 2], [3, None], None]),
        (pa.list_(pa.binary()), [[b"a", b"\\\x00"], [b"b\xff"], None]),
        (pa.map_(pa.string(), pa.int64()), [[("a", 1)], [("b", 2)], None]),
        (
            pa.struct([pa.field("name", pa.string()), pa.field("count", pa.int64())]),
            [{"name": "a", "count": 1}, {"name": "b", "count": 2}, None],
        ),
        (
            pa.struct(
                [
                    pa.field("at", pa.timestamp("us", tz="UTC")),
                    pa.field("evidence", pa.binary()),
                ]
            ),
            [
                {"at": datetime(2025, 1, 1, tzinfo=UTC), "evidence": b"a\x00"},
                {"at": datetime(2025, 1, 2, tzinfo=UTC), "evidence": b"b\xff"},
                None,
            ],
        ),
        (
            pa.struct(
                [
                    pa.field("at", pa.timestamp("us", tz="America/Chicago")),
                    pa.field("evidence", pa.binary()),
                ]
            ),
            [
                {
                    "at": datetime(2025, 1, 1, tzinfo=ZoneInfo("America/Chicago")),
                    "evidence": b"a\x00",
                },
                {
                    "at": datetime(2025, 7, 2, tzinfo=ZoneInfo("America/Chicago")),
                    "evidence": b"b\xff",
                },
                None,
            ],
        ),
    ],
)
def test_native_aggregate_matches_python_for_arrow_value_types(
    arrow_type: pa.DataType,
    values: list[object],
) -> None:
    table = pa.table(
        {
            "id": pa.array(["same"] * len(values)),
            "value": pa.array(values, type=arrow_type),
        }
    )
    python_rows = table.to_pylist()
    expected = aggregate_rows_per_identity(
        RowSource.from_list(python_rows),
        identity_columns=["id"],
        allow_blank_identity_values=False,
    )
    actual_source = aggregate_row_source(
        native_source(table),
        identity_columns=["id"],
        allow_blank_identity_values=False,
    )
    try:
        actual = list(actual_source)
    finally:
        actual_source.close()
    assert _canon(actual) == _canon(expected)


def test_native_latest_preserves_utc_timestamps_and_binary_rows() -> None:
    from backend.modules.ontology.tabular_mapping.materialization.keys import (
        _dedupe_latest_per_identity,
    )

    table = pa.table(
        {
            "id": ["a", "a", "b"],
            "seen_at": pa.array(
                [
                    datetime(2025, 1, 1, tzinfo=UTC),
                    datetime(2025, 1, 2, tzinfo=UTC),
                    datetime(2025, 1, 3, tzinfo=UTC),
                ],
                type=pa.timestamp("us", tz="UTC"),
            ),
            "evidence": pa.array([b"old", b"new\x00", b"other"], type=pa.binary()),
        }
    )
    selected = _dedupe_latest_per_identity(
        native_source(table), identity_columns=["id"], recency_column="seen_at"
    )
    try:
        assert _canon(list(selected)) == _canon([table.to_pylist()[1], table.to_pylist()[2]])
    finally:
        selected.close()


def test_native_latest_matches_null_tie_and_first_identity_order_oracle() -> None:
    from backend.modules.ontology.tabular_mapping.materialization.keys import (
        _dedupe_latest_per_identity,
    )

    table = pa.table(
        {
            "id": ["b", "a", "b", "a", "c", "c"],
            "recency": [None, 3, 5, 3, None, None],
            "value": ["b-old", "a-first", "b-new", "a-tie", "c-first", "c-last"],
        }
    )
    expected_source = _dedupe_latest_per_identity(
        RowSource.from_list(table.to_pylist()),
        identity_columns=["id"],
        recency_column="recency",
    )
    actual_source = _dedupe_latest_per_identity(
        native_source(table), identity_columns=["id"], recency_column="recency"
    )
    try:
        assert _canon(list(actual_source)) == _canon(list(expected_source))
        assert [row["value"] for row in actual_source] == ["b-new", "a-first", "c-first"]
    finally:
        actual_source.close()
        expected_source.close()


def test_native_latest_matches_python_nan_zero_and_null_identity_semantics() -> None:
    from backend.modules.ontology.tabular_mapping.materialization.keys import (
        _dedupe_latest_per_identity,
    )

    table = pa.table(
        {
            "id": pa.array([float("nan"), float("nan"), 0.0, -0.0, None, None]),
            "value": list(range(6)),
        }
    )
    expected_source = _dedupe_latest_per_identity(
        RowSource.from_list(table.to_pylist()), identity_columns=["id"], recency_column=None
    )
    actual_source = _dedupe_latest_per_identity(
        native_source(table), identity_columns=["id"], recency_column=None
    )
    try:
        assert _canon(list(actual_source)) == _canon(list(expected_source))
    finally:
        actual_source.close()
        expected_source.close()
