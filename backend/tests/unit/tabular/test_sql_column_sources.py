"""Column dependencies follow SQL expressions, never coincidentally equal values."""

import duckdb
import pytest

from backend.core.transforms.sql.column_sources import column_dependencies

pytestmark = pytest.mark.unit

INPUTS = {
    "people": [(name, {("people-id", name)}) for name in ("name", "team")],
    "payments": [(name, {("payments-id", name)}) for name in ("person", "amount")],
}


def dependencies(sql, names):
    with duckdb.connect() as conn:
        return column_dependencies(conn, sql, INPUTS, names)


def test_renames_ctes_unions_and_computed_values():
    result = dependencies(
        "WITH names AS (SELECT name AS label FROM people UNION ALL "
        "SELECT person FROM payments), labelled AS (SELECT upper(label) AS display FROM names) "
        "SELECT display AS caption, 'constant' AS literal FROM labelled",
        ["caption", "literal"],
    )
    assert result == {
        "caption": [
            {"table_id": "payments-id", "column": "person"},
            {"table_id": "people-id", "column": "name"},
        ],
        "literal": [],
    }


def test_join_and_case_include_expression_inputs_without_claiming_a_branch():
    result = dependencies(
        "SELECT coalesce(p.name, m.person) AS name, "
        "CASE WHEN p.team = 'red' THEN m.amount * 2 ELSE 0 END AS amount "
        "FROM people p LEFT JOIN payments m ON p.name = m.person",
        ["name", "amount"],
    )
    assert result["name"] == [
        {"table_id": "payments-id", "column": "person"},
        {"table_id": "people-id", "column": "name"},
    ]
    assert result["amount"] == [
        {"table_id": "payments-id", "column": "amount"},
        {"table_id": "people-id", "column": "team"},
    ]


def test_stars_explicit_aliases_aggregates_and_projection_aliases():
    assert dependencies("SELECT p.* EXCLUDE(team) FROM people p", ["name"]) == {
        "name": [{"table_id": "people-id", "column": "name"}],
    }
    assert dependencies(
        "SELECT sum(amount) AS total, total * 2 AS doubled FROM payments", ["total", "doubled"]
    ) == {name: [{"table_id": "payments-id", "column": "amount"}] for name in ["total", "doubled"]}
    assert dependencies("WITH p(a,b) AS (SELECT * FROM people) SELECT b FROM p", ["b"]) == {
        "b": [{"table_id": "people-id", "column": "team"}],
    }


def test_whole_row_json_tracks_columns_and_preserves_duckdb_name_precedence():
    with duckdb.connect() as conn:
        conn.execute("CREATE TABLE people(name VARCHAR, team VARCHAR)")
        conn.execute("INSERT INTO people VALUES ('Ada', 'red')")
        sql = "SELECT CAST(to_json(src) AS VARCHAR) AS payload FROM people src"
        assert conn.execute(sql).fetchall() == [('{"name":"Ada","team":"red"}',)]
        assert column_dependencies(conn, sql, INPUTS, ["payload"]) == {
            "payload": [{"table_id": "people-id", "column": col} for col in ("name", "team")]
        }
        sql = "SELECT name AS src, to_json(src) AS payload FROM people src"
        assert conn.execute(sql).fetchall() == [("Ada", '{"name":"Ada","team":"red"}')]
        assert column_dependencies(conn, sql, INPUTS, ["src", "payload"]) == {
            "src": [{"table_id": "people-id", "column": "name"}],
            "payload": [{"table_id": "people-id", "column": col} for col in ("name", "team")],
        }
        sql = "SELECT to_json(name) AS payload FROM people name"
        assert conn.execute(sql).fetchall() == [('"Ada"',)]
        assert column_dependencies(conn, sql, INPUTS, ["payload"]) == {
            "payload": [{"table_id": "people-id", "column": "name"}]
        }


@pytest.mark.parametrize(
    "sql,names",
    [
        ("SELECT * FROM people", ["wrong-shape"]),
        ("SELECT * FROM unknown", ["name"]),
        ("WITH RECURSIVE p(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM p) SELECT x FROM p", ["x"]),
    ],
)
def test_a_query_whose_structure_cannot_be_bound_makes_no_claim(sql, names):
    assert dependencies(sql, names) is None


@pytest.mark.parametrize(
    "sql,names",
    [
        ("SELECT name FROM people p JOIN people q ON p.team=q.team", ["name"]),
        ("SELECT (SELECT amount FROM payments LIMIT 1) FROM people", ["amount"]),
    ],
)
def test_an_expression_that_cannot_be_bound_claims_nothing_for_its_column(sql, names):
    assert dependencies(sql, names) == {}


def test_an_unbound_expression_withholds_only_the_columns_computed_from_it():
    # A header guard: the scalar subquery feeds a join condition, never an
    # output column, so every projected column keeps its dependencies.
    result = dependencies(
        "WITH raw AS (SELECT *, row_number() OVER () AS rn FROM people), "
        "guard AS (SELECT CASE WHEN count(*) = 1 THEN (SELECT min(rn) FROM raw) "
        "ELSE error('header changed') END AS header_rn FROM raw WHERE team = 'red'), "
        "tagged AS (SELECT r.name, g.header_rn AS first_row "
        "FROM guard g JOIN raw r ON r.rn > g.header_rn) "
        "SELECT upper(name) AS label, first_row, "
        "(SELECT max(amount) FROM payments) AS top_amount FROM tagged",
        ["label", "first_row", "top_amount"],
    )
    assert result == {"label": [{"table_id": "people-id", "column": "name"}]}


def test_a_union_with_an_unbound_branch_claims_nothing_for_that_column():
    result = dependencies(
        "SELECT name, team FROM people UNION ALL "
        "SELECT (SELECT person FROM payments LIMIT 1), team FROM people",
        ["name", "team"],
    )
    assert result == {"team": [{"table_id": "people-id", "column": "team"}]}


def test_a_shorter_column_alias_list_renames_only_a_prefix():
    result = dependencies("SELECT * FROM people AS p(person)", ["person", "team"])
    assert result == {
        "person": [{"table_id": "people-id", "column": "name"}],
        "team": [{"table_id": "people-id", "column": "team"}],
    }
