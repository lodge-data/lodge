"""The Python timestamp mirror must agree with the DuckDB expression.

The cache writer reads Arrow cells directly, so it cannot use
``timestamp_expression``; it uses ``timestamp_normalizer`` instead. If the two
drift, a cached series and a source read report different instants for the same
observation. This runs both over the same inputs and asserts they match, so the
pair cannot drift silently.
"""

from datetime import date, datetime
from types import SimpleNamespace

import duckdb
import pytest

from backend.modules.ontology.timeseries.sql import (
    timestamp_expression,
    timestamp_normalizer,
)


def _datatable(column_type: str):
    return SimpleNamespace(columns=[{"name": "ts", "type": column_type}])


@pytest.mark.parametrize(
    "column_type, values",
    [
        # Bare-year seasons: the case that broke the backfill on a real mapping.
        ("INTEGER", ["2020", "2021", "1999", "9999", "1000"]),
        ("TEXT", ["2020", "2024"]),
        # ISO strings through a non-temporal declared type.
        ("TEXT", ["2023-01-15", "2023-01-15 10:30:00"]),
        # Declared temporal.
        ("DATE", ["2023-01-15"]),
        ("TIMESTAMP", ["2023-01-15 10:30:00"]),
    ],
)
def test_python_mirror_matches_the_duckdb_expression(column_type, values):
    datatable = _datatable(column_type)
    sql_expr = timestamp_expression(datatable, "ts")
    normalize = timestamp_normalizer(datatable, "ts")
    con = duckdb.connect(":memory:")
    try:
        for value in values:
            cast = "TRY_CAST(? AS %s)" % column_type
            con.execute(f"CREATE OR REPLACE TABLE dt AS SELECT {cast} AS ts", [value])
            expected = con.execute(f"SELECT {sql_expr} FROM dt").fetchone()[0]
            raw = con.execute("SELECT ts FROM dt").fetchone()[0]
            got = normalize(raw)
            # observed_at is timestamp[], so a DATE cell becomes midnight --
            # the same widening Postgres performs on insert. Compare instants,
            # not Python types.
            if isinstance(expected, date) and not isinstance(expected, datetime):
                expected = datetime(expected.year, expected.month, expected.day)
            assert got == expected, f"{column_type} {value!r}: python={got!r} duckdb={expected!r}"
    finally:
        con.close()


def test_a_bare_year_becomes_the_mid_year_probe_instant():
    """Mid-year, not January, so year-keyed series agree with valid time."""
    normalize = timestamp_normalizer(_datatable("INTEGER"), "ts")
    assert normalize(2020) == datetime(2020, 7, 1)
    assert normalize("2020") == datetime(2020, 7, 1)


def test_unparseable_cells_drop_out_rather_than_inventing_an_instant():
    normalize = timestamp_normalizer(_datatable("TEXT"), "ts")
    assert normalize(None) is None
    assert normalize("") is None
    assert normalize("not a date") is None


def test_an_aware_instant_is_reduced_to_the_naive_utc_frame():
    """Arrays are stored naive UTC; a tz-aware cell must not carry an offset in."""
    from datetime import timezone

    normalize = timestamp_normalizer(_datatable("TIMESTAMP"), "ts")
    got = normalize(datetime(2023, 1, 15, 10, 30, tzinfo=timezone.utc))
    assert got == datetime(2023, 1, 15, 10, 30) and got.tzinfo is None
