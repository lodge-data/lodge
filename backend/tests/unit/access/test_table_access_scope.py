"""Row masks, column drops and file summaries for governed table reads."""

from __future__ import annotations

import uuid

import pyarrow as pa
import pytest

from backend.core.tables.access import (
    ACCESS_TUPLE_COLUMN,
    FileDisposition,
    TableAccessScope,
    column_requirements,
    summarize_tuple_column,
)

A, B, C = (str(uuid.uuid4()) for _ in range(3))


def _table(tuples: list[str | None]) -> pa.Table:
    return pa.table(
        {
            "id": list(range(len(tuples))),
            "name": [f"n{i}" for i in range(len(tuples))],
            ACCESS_TUPLE_COLUMN: pa.array(tuples, type=pa.string()),
        }
    )


def test_open_rows_and_visible_tuples_pass_and_hidden_tuples_do_not() -> None:
    scope = TableAccessScope.viewer([A])
    governed = scope.govern_rows(_table([A, B, None, C, A]))
    assert governed.column("id").to_pylist() == [0, 2, 4]
    assert ACCESS_TUPLE_COLUMN not in governed.column_names


def test_tuple_column_is_kept_only_when_asked() -> None:
    kept = TableAccessScope.viewer([A]).govern_rows(_table([A, B]), keep_tuple_column=True)
    assert kept.column(ACCESS_TUPLE_COLUMN).to_pylist() == [A]


def test_empty_visible_set_leaves_only_open_rows() -> None:
    assert TableAccessScope.viewer([]).govern_rows(_table([A, None, B])).column(
        "id"
    ).to_pylist() == [1]


def test_table_without_the_column_is_open_to_everyone() -> None:
    table = pa.table({"id": [1, 2]})
    assert TableAccessScope.viewer([]).govern_rows(table) is table


def test_dictionary_encoded_tuple_column_is_masked() -> None:
    table = _table([A, B, None])
    encoded = table.set_column(
        table.schema.get_field_index(ACCESS_TUPLE_COLUMN),
        ACCESS_TUPLE_COLUMN,
        table.column(ACCESS_TUPLE_COLUMN).dictionary_encode(),
    )
    assert TableAccessScope.viewer([B]).govern_rows(encoded).column("id").to_pylist() == [1, 2]


def test_all_null_untyped_column_is_open() -> None:
    table = pa.table({"id": [1, 2], ACCESS_TUPLE_COLUMN: pa.nulls(2)})
    assert TableAccessScope.viewer([]).govern_rows(table).num_rows == 2


def test_tuple_ids_compare_case_insensitively() -> None:
    scope = TableAccessScope.viewer([A.upper()])
    assert scope.govern_rows(_table([A])).num_rows == 1
    assert scope.sees_tuple(A) and not scope.sees_tuple(B) and scope.sees_tuple(None)


def test_columns_need_every_marking() -> None:
    m1, m2 = str(uuid.uuid4()), str(uuid.uuid4())
    columns = [
        {"name": "id"},
        {"name": "Salary", "access_markings": [m1]},
        {"name": "ssn", "access_markings": [m1, m2]},
    ]
    assert column_requirements(columns) == {
        "Salary": frozenset({m1}),
        "ssn": frozenset({m1, m2}),
    }
    partial = TableAccessScope.viewer([], [m1])
    assert partial.hidden_columns(columns) == {"ssn"}
    assert [c["name"] for c in partial.visible_column_defs(columns)] == ["id", "Salary"]
    assert TableAccessScope.viewer([], [m1, m2]).hidden_columns(columns) == frozenset()
    assert TableAccessScope.viewer([]).hidden_columns(columns) == {"salary", "ssn"}


def test_hidden_columns_match_physical_names_regardless_of_case() -> None:
    scope = TableAccessScope.viewer([])
    hidden = scope.hidden_columns([{"name": "Salary", "access_markings": [str(uuid.uuid4())]}])
    table = pa.table({"salary": [1], "id": [1]})
    assert scope.govern_columns(table, hidden).column_names == ["id"]


@pytest.mark.parametrize(
    ("tuples", "open_rows", "expected"),
    [
        (frozenset({A}), False, FileDisposition.ALL_VISIBLE),
        (frozenset(), True, FileDisposition.ALL_VISIBLE),
        (frozenset({B}), False, FileDisposition.NONE_VISIBLE),
        (frozenset({B}), True, FileDisposition.MIXED),
        (frozenset({A, B}), False, FileDisposition.MIXED),
        (None, False, FileDisposition.MIXED),
    ],
)
def test_file_disposition_from_summary(tuples, open_rows, expected) -> None:
    assert TableAccessScope.viewer([A]).disposition(tuples, open_rows) is expected


def test_summary_of_written_table() -> None:
    summary = summarize_tuple_column(_table([A, A, None, B]))
    assert summary is not None
    assert summary.tuples == {A, B} and summary.has_open_rows
    open_summary = summarize_tuple_column(pa.table({"id": [1]}))
    assert open_summary is not None
    assert open_summary.tuples == frozenset() and open_summary.has_open_rows
    assert summarize_tuple_column(_table([A])).has_open_rows is False


def test_oversized_tuple_sets_are_recorded_as_unknown() -> None:
    ids = [str(uuid.uuid4()) for _ in range(1_100)]
    summary = summarize_tuple_column(_table(ids))
    assert summary is not None and summary.tuples is None
