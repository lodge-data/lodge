"""Old-vs-new equivalence tests for Arrow-backed materialization scans."""

from __future__ import annotations

import logging
import math
import uuid
from datetime import date, datetime
from types import SimpleNamespace
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.core.tables.duckdb.arrow_stream import DataTableArrowStream
from backend.core.tables.storage.tiered_read import TieredRowStream, _row_stream_over
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _dedupe_latest_per_identity,
    _safe_row_key,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow import (
    _order_key,
    _Shadow,
    time_series_shadow_values,
)
from backend.tests.support.table_access import system_governor

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")

DATATABLE_ID = uuid.uuid4()


def _legacy_dedupe_latest_per_identity(rows, *, identity_columns, recency_column):
    logger = logging.getLogger(__name__)
    latest: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        identity = tuple(row.get(col) for col in identity_columns)
        prior = latest.get(identity)
        if prior is None:
            latest[identity] = row
            continue
        if recency_column is None:
            continue
        recency = row.get(recency_column)
        prior_recency = prior.get(recency_column)
        if recency is None:
            continue
        if prior_recency is None:
            latest[identity] = row
            continue
        try:
            if recency > prior_recency:
                latest[identity] = row
        except TypeError:
            logger.warning("mixed-type recency for %r", identity)
            continue
    return list(latest.values())


def _legacy_time_series_shadow_values(*, time_series_properties, rows, row_key_for):
    if not time_series_properties:
        return {}
    specs = [
        (
            str(spec["property"]),
            str(spec["value_column"]),
            str(spec["timestamp_column"]),
            str(spec.get("shadow") or "latest"),
        )
        for spec in time_series_properties
    ]
    shadows: dict[str, dict[str, _Shadow]] = {}
    for row in rows:
        row_key = row_key_for(row)
        if row_key is None:
            continue
        for prop, value_column, timestamp_column, function in specs:
            value = row.get(value_column)
            if value in (None, ""):
                continue
            stamp = row.get(timestamp_column)
            if stamp in (None, ""):
                continue
            slot = shadows.setdefault(row_key, {})
            shadow = slot.get(prop)
            if shadow is None:
                shadow = slot[prop] = _Shadow(function)
            shadow.observe(_order_key(stamp), value)
    return {
        row_key: {
            prop: value
            for prop, value in ((prop, shadow.result()) for prop, shadow in props.items())
            if value is not None
        }
        for row_key, props in shadows.items()
    }


def _file_one() -> pa.Table:
    return pa.table(
        {
            "team_id": ["duke", "duke", "unc", "", "duke", None, "unc", "nan-team"],
            "season": pa.array([2019, 2019, 2019, 2019, 2020, 2020, 2020, 2020], pa.int64()),
            "is_offense": [True, False, True, True, True, False, None, True],
            "side": [
                "Offense",
                " defense ",
                "OFFENSE",
                "offense",
                "offense",
                "x",
                "n/a",
                "offense",
            ],
            "game_date": [
                date(2019, 11, 5),
                date(2019, 11, 5),
                date(2019, 11, 9),
                None,
                date(2020, 1, 1),
                date(2020, 1, 2),
                date(2020, 1, 3),
                date(2020, 1, 4),
            ],
            "points": pa.array([70, 65, 80, 1, None, 3, 77, 55], pa.int64()),
            "rating": pa.array([1.5, math.nan, 2.0, 0.0, -0.0, None, 3.25, math.nan], pa.float64()),
            "recency": pa.array([3, 1, 2, 9, None, 5, 5, 4], pa.int64()),
            "note": ["a", "", None, "b", "c", "", "d", "e"],
        }
    )


def _file_two() -> pa.Table:
    return pa.table(
        {
            "team_id": ["duke", "unc", "duke", "duke", "unc"],
            "season": pa.array([2020, 2020, 2021, 2021, 2021], pa.int64()),
            "is_offense": [True, False, True, True, False],
            "side": ["offense", "defense", "offense", "offense", "defense"],
            "game_date": [
                date(2020, 2, 1),
                date(2020, 2, 1),
                date(2021, 3, 3),
                date(2021, 3, 3),
                date(2021, 3, 4),
            ],
            "points": pa.array([None, 60.0, 90.0, 91.0, 62.0], pa.float64()),
            "rating": pa.array([4.0, 4.5, math.nan, 5.0, 5.5], pa.float64()),
            "recency": pa.array([7, 6, 8, 8, 10], pa.int64()),
            "extra": ["p", "q", "r", "s", "t"],
        }
    )


@pytest.fixture
def parquet_files(tmp_path) -> list[tuple[Any, Any]]:
    spilled = []
    for index, table in enumerate((_file_one(), _file_two())):
        path = tmp_path / f"file_{index}.parquet"
        pq.write_table(table, path, row_group_size=3)
        spilled.append((SimpleNamespace(id=uuid.uuid4(), row_count=table.num_rows), path))
    return spilled


def _arrow_stream(spilled) -> tuple[DataTableArrowStream, dict[uuid.UUID, set[int]]]:
    schemas = [pq.read_schema(path) for _file, path in spilled]
    unified = pa.unify_schemas(schemas, promote_options="permissive")
    first_file, second_file = spilled[0][0], spilled[1][0]
    deletes = {first_file.id: {4}, second_file.id: {0}}
    live = sum(file.row_count for file, _path in spilled) - 2
    return (
        DataTableArrowStream(
            governor=system_governor(),
            spilled=spilled,
            delete_positions=deletes,
            schema=unified,
            column_names=list(unified.names),
            live_row_count=live,
        ),
        deletes,
    )


def _stream(spilled, *, row_filter=None, batch_rows: int = 3) -> TieredRowStream:
    arrow, _deletes = _arrow_stream(spilled)
    return _row_stream_over(
        arrow,
        include_internal_columns=False,
        row_filter=row_filter,
        limit=None,
        offset=0,
        batch_rows=batch_rows,
        target_batch_bytes=16 * 1024 * 1024,
        snapshot_token=None,
    )


def _dict_rows(stream: TieredRowStream) -> list[dict[str, Any]]:
    return [row for batch in stream.iter_batches() for row in batch]


def _tuples(stream: TieredRowStream, columns: list[str]) -> list[tuple[Any, ...]]:
    assert stream.iter_columns is not None
    return [values for batch in stream.iter_columns(columns) for values in batch]


def _validation(row_filter: dict[str, Any], **overrides: Any) -> MappingValidation:
    fields: dict[str, Any] = {
        "entity_type": "team",
        "identity_columns": ["team_id"],
        "name_column": None,
        "property_mappings": [],
        "relationship_mappings": [],
        "row_filter": row_filter,
    }
    fields.update(overrides)
    return MappingValidation(**fields)


def _canon(value: Any) -> Any:
    """Equality that also pins TYPE and treats NaN as equal to itself."""
    if isinstance(value, dict):
        return {key: _canon(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canon(item) for item in value]
    if isinstance(value, float) and math.isnan(value):
        return ("float", "nan")
    return (type(value).__name__, value)


ROW_FILTERS = [
    {},
    {"is_offense": True},
    {"is_offense": "true"},
    {"side": "OFFENSE"},
    {"side": "defense"},
    {"season": "2020.0"},
    {"season": 2021},
    {"points": 90},
    {"points": "91.0"},
    {"rating": 4},
    {"rating": "nan"},
    {"team_id": ""},
    {"team_id": None},
    {"note": None},
    {"missing_column": None},
    {"missing_column": "x"},
    {"is_offense": True, "season": 2020, "side": "offense"},
]


@pytest.mark.parametrize("row_filter", ROW_FILTERS)
def test_scan_filter_matches_row_matches_over_dict_rows(parquet_files, row_filter) -> None:
    validation = _validation(row_filter)
    unfiltered = _dict_rows(_stream(parquet_files))
    expected = [row for row in unfiltered if validation.row_matches(row)]

    filtered = _stream(parquet_files, row_filter=validation.row_predicates)
    assert _canon(_dict_rows(filtered)) == _canon(expected)
    assert filtered.row_count == len(unfiltered)
    assert filtered.columns == list(unfiltered[0].keys())


def test_scan_readers_agree_on_positions_across_batch_sizes(parquet_files) -> None:
    validation = _validation({"side": "offense"})
    for batch_rows in (1, 2, 3, 7, 100):
        stream = _stream(parquet_files, row_filter=validation.row_predicates, batch_rows=batch_rows)
        rows = _dict_rows(stream)
        columns = ["team_id", "missing_column", "rating", "note"]
        assert _canon(_tuples(stream, columns)) == _canon(
            [tuple(row.get(column) for column in columns) for row in rows]
        )
        assert _canon(_tuples(stream, [])) == _canon([() for _ in rows])
        positions = [len(rows) - 1, 0, 2, 2, 5]
        assert _canon(stream.take_rows(positions)) == _canon(
            [rows[position] for position in sorted(set(positions))]
        )
        assert stream.take_rows([]) == []


def test_dict_backed_stream_derives_the_same_narrow_readers(parquet_files) -> None:
    """The archive tier and test fakes derive ``iter_columns``/``take_rows``
    from dict batches; they must agree with the Arrow projections."""
    arrow_stream = _stream(parquet_files)
    rows = _dict_rows(arrow_stream)
    derived = TieredRowStream(
        columns=arrow_stream.columns,
        source="archive",
        row_count=len(rows),
        iter_batches=lambda: iter([rows[:4], rows[4:5], rows[5:]]),
    )
    columns = ["rating", "team_id", "nope"]
    assert _canon(_tuples(derived, columns)) == _canon(_tuples(arrow_stream, columns))
    assert _canon(derived.take_rows([1, 4, 9])) == _canon(arrow_stream.take_rows([1, 4, 9]))


@pytest.mark.parametrize("recency_column", [None, "recency", "rating", "game_date", "note"])
@pytest.mark.parametrize("identity_columns", [["team_id"], ["team_id", "season"], ["rating"]])
def test_dedupe_matches_legacy_over_dict_rows(
    parquet_files, identity_columns, recency_column, caplog
) -> None:
    validation = _validation({"is_offense": True})
    stream = _stream(parquet_files, row_filter=validation.row_predicates)
    rows = _dict_rows(stream)
    expected = _legacy_dedupe_latest_per_identity(
        rows, identity_columns=identity_columns, recency_column=recency_column
    )
    source = RowSource.from_stream(
        stream,
        stage=lambda: "preparing_rows",
        progress_callback=None,
        suspend_progress=lambda: False,
    )
    with _dedupe_latest_per_identity(
        source, identity_columns=identity_columns, recency_column=recency_column
    ) as actual:
        assert _canon(list(actual)) == _canon(expected)
    with _dedupe_latest_per_identity(
        RowSource.from_list(rows),
        identity_columns=identity_columns,
        recency_column=recency_column,
    ) as fallback:
        assert _canon(list(fallback)) == _canon(expected)


def test_dedupe_mixed_type_recency_fails_closed_before_partial_output() -> None:
    rows = [
        {"id": "a", "when": 1, "v": 1},
        {"id": "a", "when": "2", "v": 2},
        {"id": "a", "when": 3, "v": 3},
        {"id": "b", "when": None, "v": 4},
        {"id": "b", "when": 0, "v": 5},
    ]
    from backend.modules.ontology.tabular_mapping.materialization.native_store import (
        NativeReductionInputError,
    )

    with pytest.raises(NativeReductionInputError, match="common typed representation"):
        _dedupe_latest_per_identity(
            RowSource.from_list(rows), identity_columns=["id"], recency_column="when"
        )


def test_row_per_entity_reduction_preserves_each_invalid_identity_row() -> None:
    rows = [
        {"id": "a", "value": "old"},
        {"id": None, "value": "missing-one"},
        {"id": "", "value": "blank"},
        {"id": "a", "value": "new"},
        {"id": None, "value": "missing-two"},
    ]
    with _dedupe_latest_per_identity(
        RowSource.from_list(rows),
        identity_columns=["id"],
        recency_column=None,
        prefer_last=True,
        preserve_invalid_rows=True,
        preserve_source_values=True,
    ) as selected:
        assert [row["value"] for row in selected] == [
            "missing-one",
            "blank",
            "new",
            "missing-two",
        ]
        assert selected.source_observation_count == len(rows)


SHADOW_SPECS = [
    {"property": "pts_latest", "value_column": "points", "timestamp_column": "game_date"},
    {
        "property": "pts_first",
        "value_column": "points",
        "timestamp_column": "game_date",
        "shadow": "first",
    },
    {
        "property": "pts_mean",
        "value_column": "points",
        "timestamp_column": "game_date",
        "shadow": "mean",
    },
    {
        "property": "pts_sum",
        "value_column": "points",
        "timestamp_column": "recency",
        "shadow": "sum",
    },
    {
        "property": "pts_max",
        "value_column": "points",
        "timestamp_column": "season",
        "shadow": "max",
    },
    {
        "property": "rating_min",
        "value_column": "rating",
        "timestamp_column": "game_date",
        "shadow": "min",
    },
    {"property": "games", "value_column": "rating", "timestamp_column": "side", "shadow": "count"},
    {"property": "note_latest", "value_column": "note", "timestamp_column": "note"},
    {"property": "ghost", "value_column": "missing", "timestamp_column": "game_date"},
]


@pytest.mark.parametrize("row_filter", [{}, {"is_offense": True}, {"side": "defense"}])
@pytest.mark.parametrize("allow_blank", [False, True])
def test_shadow_fold_matches_legacy_over_dict_rows(parquet_files, row_filter, allow_blank) -> None:
    validation = _validation(
        row_filter,
        identity_columns=["team_id", "season"],
        aggregation="time_series",
        allow_blank_identity_values=allow_blank,
        time_series_properties=SHADOW_SPECS,
    )

    def row_key_for(row: dict[str, Any]) -> str | None:
        return _safe_row_key(datatable_id=DATATABLE_ID, validation=validation, row=row)

    stream = _stream(parquet_files, row_filter=validation.row_predicates)
    rows = _dict_rows(stream)
    expected = _legacy_time_series_shadow_values(
        time_series_properties=SHADOW_SPECS, rows=rows, row_key_for=row_key_for
    )
    source = RowSource.from_stream(
        stream,
        stage=lambda: "folding_time_series_values",
        progress_callback=None,
        suspend_progress=lambda: False,
    )
    actual = time_series_shadow_values(
        time_series_properties=SHADOW_SPECS,
        rows=source,
        identity_columns=validation.identity_columns,
        row_key_for=row_key_for,
    )
    assert _canon(actual) == _canon(expected)
    assert expected, "fixture must exercise the fold"


def test_shadow_fold_order_key_cache_is_per_type() -> None:
    """``1`` and ``True`` and ``1.0`` are equal as dict keys but order
    differently; the memo must not let one stamp's key answer for another."""
    rows = [
        {"id": "a", "ts": True, "v": 1},
        {"id": "a", "ts": 1, "v": 2},
        {"id": "a", "ts": 1.0, "v": 3},
        {"id": "a", "ts": "1", "v": 4},
        {"id": "a", "ts": datetime(2020, 1, 1), "v": 5},
        {"id": "a", "ts": date(2020, 1, 1), "v": 6},
        {"id": "a", "ts": "2020-01-01", "v": 7},
    ]
    specs = [
        {"property": "latest", "value_column": "v", "timestamp_column": "ts"},
        {"property": "first", "value_column": "v", "timestamp_column": "ts", "shadow": "first"},
    ]
    expected = _legacy_time_series_shadow_values(
        time_series_properties=specs, rows=rows, row_key_for=lambda row: row["id"]
    )
    actual = time_series_shadow_values(
        time_series_properties=specs,
        rows=RowSource.from_list(rows),
        identity_columns=["id"],
        row_key_for=lambda row: row["id"],
    )
    assert actual == expected == {"a": {"latest": 7, "first": 1}}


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
    assert source.take_rows([6, 0]) == [rows[6], rows[0]]
    silent["value"] = True
    assert list(source) == rows
    assert reports == [
        ("preparing_rows", 0, 7),
        ("preparing_rows", 7, 7),
        ("folding_time_series_values", 0, 7),
        ("folding_time_series_values", 7, 7),
    ]


def test_progress_probes_keep_their_cadence_across_rejected_batches(parquet_files) -> None:
    """Every report is a cancellation probe. A filter that rejects most of a
    table must not stretch the gap between probes: the cadence is counted in
    source batches, and the scan hands over the batches it emptied."""
    reports: list[tuple[str, int | None, int | None]] = []
    stream = _stream(parquet_files, row_filter={"team_id": lambda value: False}, batch_rows=1)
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
