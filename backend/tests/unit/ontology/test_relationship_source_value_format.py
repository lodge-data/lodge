"""The json_array contract, and that both engines read it the same way.

The Python engine parses the whole array per row; the native engine unnests it
in DuckDB and decodes one element at a time. These tests pin the shared rules
and then assert the two paths agree on the same inputs, because a mapping that
produced different edges depending on which engine ran it would be worse than
no fan-out at all.
"""

from __future__ import annotations

import json

import pytest

from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.materialization.native_source_fanout import (
    FAN_COLUMN,
    fanned_source_relation,
    invalid_array_predicate,
)
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError
from backend.modules.ontology.tabular_mapping.source_value_format import (
    JSON_ARRAY_FORMAT,
    SCALAR_FORMAT,
    decode_fanned_element,
    fanned_source_values,
    is_fanned,
    normalize_source_value_format,
)

# One cell per case, reused by the Python and the native assertions so the two
# engines are compared on identical input rather than on two similar lists.
_NAMES_NOTHING = [
    None,
    "",
    "   ",
    "[]",
    "null",
    '[null, ""]',
]
_NAMES_TARGETS = {
    '["WYZ110","WYZ111","WYZ112"]': ["WYZ110", "WYZ111", "WYZ112"],
    '["WYZ110","WYZ110"]': ["WYZ110"],
    '["WYZ110", null, "", "WYZ111"]': ["WYZ110", "WYZ111"],
    "[5, 6]": [5, 6],
    '["5", 5]': ["5", 5],
    '["only"]': ["only"],
}
_UNREADABLE = [
    '{"a": 1}',
    "not json at all",
    '"WYZ110"',
    "5",
    "true",
]


def test_absent_format_is_scalar_and_typos_are_rejected() -> None:
    assert normalize_source_value_format(None, label="x") == SCALAR_FORMAT
    assert normalize_source_value_format(SCALAR_FORMAT, label="x") == SCALAR_FORMAT
    assert normalize_source_value_format(JSON_ARRAY_FORMAT, label="x") == JSON_ARRAY_FORMAT
    for bad in ("jsonarray", "json-array", "JSON_ARRAY", "array", 1, True, []):
        with pytest.raises(MappingValidationError, match="must be one of"):
            normalize_source_value_format(bad, label="x")


def test_is_fanned_reads_the_normalized_field() -> None:
    assert is_fanned({"source_value_format": JSON_ARRAY_FORMAT}) is True
    assert is_fanned({"source_value_format": SCALAR_FORMAT}) is False
    assert is_fanned({}) is False


@pytest.mark.parametrize("value", _NAMES_NOTHING)
def test_cells_that_name_nothing_yield_no_keys(value: object) -> None:
    assert fanned_source_values(value, column="zones", row_index=0) == []


@pytest.mark.parametrize(("value", "expected"), list(_NAMES_TARGETS.items()))
def test_arrays_yield_their_distinct_non_blank_elements(value: str, expected: list) -> None:
    assert fanned_source_values(value, column="zones", row_index=0) == expected


def test_a_json_string_element_is_not_the_same_key_as_a_number() -> None:
    # The target identity coercion refuses text against an integer column on
    # purpose, so collapsing these would invent matches.
    values = fanned_source_values('["5", 5]', column="zones", row_index=0)
    assert values == ["5", 5]
    assert [type(value) for value in values] == [str, int]


def test_an_already_decoded_list_is_accepted() -> None:
    assert fanned_source_values(["A", "A", None, "B"], column="zones", row_index=0) == ["A", "B"]


@pytest.mark.parametrize("value", _UNREADABLE)
def test_unreadable_cells_are_row_errors_naming_the_column_and_row(value: str) -> None:
    with pytest.raises(RowDataError) as excinfo:
        fanned_source_values(value, column="zones", row_index=41)
    message = str(excinfo.value)
    assert "row 41" in message
    assert "'zones'" in message
    assert "json_array" in message


def test_a_failure_message_describes_the_cell_without_quoting_it() -> None:
    # These messages persist on the run and are readable by anyone who can see
    # it. The failure that produces them is a mapping pointed at the wrong
    # column, so the cell may hold anything the table holds.
    secret = '{"ssn": "123-45-6789", "card": "4111111111111111"}'
    with pytest.raises(RowDataError) as excinfo:
        fanned_source_values(secret, column="zones", row_index=0)
    message = str(excinfo.value)
    assert "123-45-6789" not in message
    assert "4111111111111111" not in message
    assert "ssn" not in message
    # It still says enough to diagnose the mistake.
    assert "JSON object with 2 key(s)" in message
    assert len(message) < 200


def test_a_non_json_cell_is_described_by_size_not_content() -> None:
    with pytest.raises(RowDataError) as excinfo:
        fanned_source_values("4111111111111111x", column="zones", row_index=0)
    message = str(excinfo.value)
    assert "4111111111111111" not in message
    assert "17 character(s)" in message


def test_decode_fanned_element_round_trips_json_text() -> None:
    assert decode_fanned_element('"WYZ110"') == "WYZ110"
    assert decode_fanned_element("5") == 5
    assert decode_fanned_element('"5"') == "5"
    assert decode_fanned_element("null") is None
    assert decode_fanned_element('""') is None
    assert decode_fanned_element("not json") is None
    assert decode_fanned_element(None) is None


def _duckdb_fan(cells: list[object]) -> dict[int, list[object]]:
    """Run the native fan over the same cells and decode what it produced."""

    duckdb = pytest.importorskip("duckdb")
    connection = duckdb.connect()
    connection.execute(
        'CREATE TABLE lodge_source ("__lodge_prepare_ordinal" INTEGER, zones VARCHAR)'
    )
    connection.executemany(
        "INSERT INTO lodge_source VALUES (?, ?)",
        [(index, cell) for index, cell in enumerate(cells)],
    )
    rows = connection.execute(
        f'SELECT "__lodge_prepare_ordinal", "{FAN_COLUMN}" '
        f"FROM {fanned_source_relation('zones')} fanned "
        f'ORDER BY "__lodge_prepare_ordinal"'
    ).fetchall()
    fanned: dict[int, list[object]] = {index: [] for index in range(len(cells))}
    for index, element in rows:
        fanned[int(index)].append(decode_fanned_element(element))
    return fanned


def _duckdb_invalid(cells: list[object]) -> list[int]:
    duckdb = pytest.importorskip("duckdb")
    connection = duckdb.connect()
    connection.execute(
        'CREATE TABLE lodge_source ("__lodge_prepare_ordinal" INTEGER, zones VARCHAR)'
    )
    connection.executemany(
        "INSERT INTO lodge_source VALUES (?, ?)",
        [(index, cell) for index, cell in enumerate(cells)],
    )
    return [
        int(row[0])
        for row in connection.execute(
            '  SELECT "__lodge_prepare_ordinal" FROM lodge_source '
            f"WHERE {invalid_array_predicate('zones')} "
            '  ORDER BY "__lodge_prepare_ordinal"'
        ).fetchall()
    ]


def _keys(values: list[object]) -> list[str]:
    """Comparable, order-independent view of one cell's keys.

    Element ORDER is deliberately not part of the contract: the native fan's
    output order does not survive the joins the compiler wraps it in, so
    promising it would be a promise only one engine keeps. Type is part of the
    contract, hence repr rather than str -- 5 and "5" must not compare equal.
    """

    return sorted(repr(value) for value in values)


def test_native_fan_yields_the_same_keys_as_the_python_parser() -> None:
    cells = [*_NAMES_NOTHING, *_NAMES_TARGETS]
    fanned = _duckdb_fan(cells)
    for index, cell in enumerate(cells):
        expected = fanned_source_values(cell, column="zones", row_index=index)
        assert _keys(fanned[index]) == _keys(expected), (
            f"cell {cell!r} diverged between engines"
        )


def test_native_fan_preserves_element_types_across_engines() -> None:
    # The whole reason the native path unnests JSON text rather than VARCHAR:
    # reading elements as plain text would make these one key, and the target
    # identity coercion treats a string and a number as different on purpose.
    fanned = _duckdb_fan(['["5", 5]'])
    assert _keys(fanned[0]) == _keys(["5", 5])
    assert sorted(type(value).__name__ for value in fanned[0]) == ["int", "str"]


def test_native_and_python_agree_on_which_rows_are_unreadable() -> None:
    cells = [*_NAMES_NOTHING, *_NAMES_TARGETS, *_UNREADABLE]
    native_invalid = set(_duckdb_invalid(cells))
    python_invalid = set()
    for index, cell in enumerate(cells):
        try:
            fanned_source_values(cell, column="zones", row_index=index)
        except RowDataError:
            python_invalid.add(index)
    assert native_invalid == python_invalid


def test_native_fan_keeps_the_other_source_columns() -> None:
    # The entity identity join runs against this same relation, so dropping a
    # column here would detach every fanned edge from its source entity.
    duckdb = pytest.importorskip("duckdb")
    connection = duckdb.connect()
    connection.execute(
        'CREATE TABLE lodge_source ("__lodge_prepare_ordinal" INTEGER, '
        "alert_id VARCHAR, sent_at VARCHAR, zones VARCHAR)"
    )
    connection.execute(
        "INSERT INTO lodge_source VALUES (0, 'alert-a', '2026-09-14', '[\"A\",\"B\"]')"
    )
    rows = connection.execute(
        f'SELECT alert_id, sent_at, "{FAN_COLUMN}" FROM {fanned_source_relation("zones")} f'
    ).fetchall()
    assert sorted((row[0], row[1], json.loads(row[2])) for row in rows) == [
        ("alert-a", "2026-09-14", "A"),
        ("alert-a", "2026-09-14", "B"),
    ]


def test_native_fan_tolerates_a_column_name_needing_quoting() -> None:
    duckdb = pytest.importorskip("duckdb")
    connection = duckdb.connect()
    connection.execute(
        'CREATE TABLE lodge_source ("__lodge_prepare_ordinal" INTEGER, "affected zones" VARCHAR)'
    )
    connection.execute("INSERT INTO lodge_source VALUES (0, '[\"A\"]')")
    rows = connection.execute(
        f'SELECT "{FAN_COLUMN}" FROM {fanned_source_relation("affected zones")} f'
    ).fetchall()
    assert [decode_fanned_element(row[0]) for row in rows] == ["A"]


def test_native_fan_collapses_repeats_without_losing_distinct_elements() -> None:
    # Which duplicate survives is decided by its position in the array rather
    # than by the scan order, so the surviving key set is a property of the
    # data and not of the query plan.
    fanned = _duckdb_fan(['["Z","A","Z","M"]', "[3,1,3]"])
    assert _keys(fanned[0]) == _keys(["Z", "A", "M"])
    assert _keys(fanned[1]) == _keys([3, 1])


def test_native_fan_exposes_only_the_source_columns_and_the_element() -> None:
    # The outer query selects `source.*` off this relation, so any scaffolding
    # left behind would travel into the compiled relationship SQL.
    duckdb = pytest.importorskip("duckdb")
    connection = duckdb.connect()
    connection.execute(
        'CREATE TABLE lodge_source ("__lodge_prepare_ordinal" INTEGER, '
        "alert_id VARCHAR, zones VARCHAR)"
    )
    connection.execute("INSERT INTO lodge_source VALUES (0, 'a', '[\"A\"]')")
    cursor = connection.execute(f"SELECT * FROM {fanned_source_relation('zones')} f")
    assert [description[0] for description in cursor.description] == [
        "__lodge_prepare_ordinal",
        "alert_id",
        FAN_COLUMN,
    ]


def test_native_fan_does_not_collide_with_a_source_column_named_like_its_scaffolding() -> None:
    duckdb = pytest.importorskip("duckdb")
    connection = duckdb.connect()
    connection.execute(
        'CREATE TABLE lodge_source ("__lodge_prepare_ordinal" INTEGER, '
        "fan_element VARCHAR, fan_source VARCHAR, zones VARCHAR)"
    )
    connection.execute("INSERT INTO lodge_source VALUES (0, 'mine', 'also mine', '[\"A\"]')")
    rows = connection.execute(
        f'SELECT fan_element, fan_source, "{FAN_COLUMN}" '
        f"FROM {fanned_source_relation('zones')} f"
    ).fetchall()
    assert rows == [("mine", "also mine", '"A"')]
