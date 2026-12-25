"""SQL transform row tracing: every output row names the input rows it came from.

Each case runs the query as written and as rewritten over real DuckDB tables,
checks that the rewrite returns the same rows, then checks the references.
"""

from __future__ import annotations

import duckdb
import pytest

from backend.core.transforms.sql.row_sources import (
    RowSourcesUnsupported,
    TracedInput,
    match_row_sources,
    rewrite_with_row_sources,
)

pytestmark = pytest.mark.unit

PEOPLE = ("__row_id", "name", "team")
INVOICES = ("__row_id", "person", "amount")


@pytest.fixture
def conn():
    connection = duckdb.connect()
    connection.execute(
        "CREATE TABLE people AS SELECT * FROM (VALUES "
        "('p1', 'Ann', 'red'), ('p2', 'Bob', 'red'), ('p3', 'Cy', 'blue')"
        ") AS t(__row_id, name, team)"
    )
    connection.execute(
        "CREATE TABLE invoices AS SELECT * FROM (VALUES "
        "('i1', 'Ann', 10), ('i2', 'Ann', 5), ('i3', 'Bob', 7), ('i4', 'Zed', 1)"
        ") AS t(__row_id, person, amount)"
    )
    connection.execute(
        "CREATE TABLE notes AS SELECT * FROM (VALUES ('Ann', 'vip')) AS t(person, note)"
    )
    yield connection
    connection.close()


INPUTS = {
    "people": TracedInput(0, True, PEOPLE),
    "invoices": TracedInput(1, True, INVOICES),
    "notes": TracedInput(2, False, ("person", "note")),
}


def traced(conn, sql: str) -> list[tuple[tuple, list[str]]]:
    rewritten = rewrite_with_row_sources(conn, sql, INPUTS)
    original = conn.execute(sql).to_arrow_table()
    matched = match_row_sources(original, conn.execute(rewritten).to_arrow_table())
    rows = [tuple(row.values()) for row in original.to_pylist()]
    return [(row, sorted(refs)) for row, refs in zip(rows, matched, strict=True)]


def test_plain_select_names_its_own_row(conn):
    assert traced(conn, "SELECT name FROM people ORDER BY name") == [
        (("Ann",), ["0:p1"]),
        (("Bob",), ["0:p2"]),
        (("Cy",), ["0:p3"]),
    ]


def test_join_names_both_sides(conn):
    result = traced(
        conn,
        "SELECT p.name, i.amount FROM people p JOIN invoices i ON i.person = p.name "
        "ORDER BY i.amount",
    )
    assert result == [
        (("Ann", 5), ["0:p1", "1:i2"]),
        (("Bob", 7), ["0:p2", "1:i3"]),
        (("Ann", 10), ["0:p1", "1:i1"]),
    ]


def test_left_join_without_a_match_names_only_the_left_row(conn):
    result = traced(
        conn,
        "SELECT p.name, i.amount FROM people p LEFT JOIN invoices i ON i.person = p.name "
        "WHERE i.amount IS NULL",
    )
    assert result == [(("Cy", None), ["0:p3"])]


def test_aggregate_names_every_folded_row(conn):
    result = traced(
        conn, "SELECT person, sum(amount) AS total FROM invoices GROUP BY person ORDER BY person"
    )
    assert result == [
        (("Ann", 15), ["1:i1", "1:i2"]),
        (("Bob", 7), ["1:i3"]),
        (("Zed", 1), ["1:i4"]),
    ]


def test_distinct_names_every_duplicate(conn):
    assert traced(conn, "SELECT DISTINCT team FROM people ORDER BY team") == [
        (("blue",), ["0:p3"]),
        (("red",), ["0:p1", "0:p2"]),
    ]


def test_union_all_and_union_distinct(conn):
    union_all = traced(
        conn,
        "SELECT name FROM people WHERE name = 'Ann' UNION ALL SELECT person FROM invoices "
        "WHERE __row_id = 'i1'",
    )
    assert sorted(refs for _, refs in union_all) == [["0:p1"], ["1:i1"]]
    union = traced(
        conn, "SELECT name FROM people WHERE name = 'Ann' UNION SELECT person FROM invoices"
    )
    by_name = dict(union)
    assert by_name[("Ann",)] == ["0:p1", "1:i1", "1:i2"]


def test_cte_and_in_subquery(conn):
    result = traced(
        conn,
        "WITH red AS (SELECT name FROM people WHERE team = 'red') "
        "SELECT person, amount FROM invoices WHERE person IN (SELECT name FROM red) "
        "ORDER BY amount",
    )
    # The IN filter decides which rows pass; only the invoice rows are copied.
    assert result == [(("Ann", 5), ["1:i2"]), (("Bob", 7), ["1:i3"]), (("Ann", 10), ["1:i1"])]


def test_whole_row_reference_ignores_the_trace_column(conn):
    result = traced(conn, "SELECT to_json(p) AS record FROM people p WHERE name = 'Ann'")
    assert result == [(('{"__row_id":"p1","name":"Ann","team":"red"}',), ["0:p1"])]


def test_input_without_row_ids_contributes_nothing(conn):
    result = traced(
        conn,
        "SELECT i.amount, n.note FROM invoices i JOIN notes n ON n.person = i.person "
        "ORDER BY amount",
    )
    assert result == [((5, "vip"), ["1:i2"]), ((10, "vip"), ["1:i1"])]


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        ("SELECT * FROM unknown_table", "unknown_table"),
        (
            "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 3) "
            "SELECT x FROM n",
            None,
        ),
        ("SELECT name FROM people NATURAL JOIN invoices", None),
    ],
)
def test_untraceable_queries_say_so(conn, sql, reason):
    with pytest.raises(RowSourcesUnsupported) as raised:
        rewrite_with_row_sources(conn, sql, INPUTS)
    if reason is not None:
        assert raised.value.reason == reason


def test_mismatched_results_are_refused(conn):
    original = conn.execute("SELECT name FROM people").to_arrow_table()
    other = conn.execute(
        "SELECT name, ['0:x'] AS __lodge_src FROM people WHERE name <> 'Ann'"
    ).to_arrow_table()
    with pytest.raises(RowSourcesUnsupported):
        match_row_sources(original, other)
