"""Aggregate conflict tracking keeps every distinct value once, in O(1) per row."""

from __future__ import annotations

from backend.modules.ontology.tabular_mapping.materialization.aggregate import (
    AGGREGATE_CONFLICT_COLUMNS,
    AGGREGATE_OBSERVED_VALUES,
    aggregate_rows_per_identity,
)


def _rows() -> list[dict[str, object]]:
    return [
        {"team": "A", "coach": "Smith", "wins": 10, "tags": ["x"]},
        {"team": "A", "coach": "Jones", "wins": 10, "tags": ["x"]},
        {"team": "A", "coach": "Smith", "wins": 12, "tags": ["y"]},
        {"team": "A", "coach": "Jones", "wins": 12, "tags": ["x"]},
        {"team": "B", "coach": "Lee", "wins": 3, "tags": []},
    ]


def test_conflicting_columns_keep_each_distinct_value_once() -> None:
    out = aggregate_rows_per_identity(
        _rows(),
        identity_columns=["team"],
        preserve_first_columns=None,
        allow_blank_identity_values=False,
    )
    by_team = {row["team"]: row for row in out}
    a = by_team["A"]
    assert a[AGGREGATE_CONFLICT_COLUMNS] == ["coach", "tags", "wins"]
    assert a[AGGREGATE_OBSERVED_VALUES]["coach"] == ["Smith", "Jones"]
    assert a[AGGREGATE_OBSERVED_VALUES]["wins"] == [10, 12]
    assert a[AGGREGATE_OBSERVED_VALUES]["tags"] == [["x"], ["y"]]
    assert a["coach"] is None and a["wins"] is None
    b = by_team["B"]
    assert b[AGGREGATE_CONFLICT_COLUMNS] == [] and b["coach"] == "Lee"


def test_many_distinct_values_stay_linear() -> None:
    rows = [{"k": "same", "v": i} for i in range(20000)] + [
        {"k": "same", "v": i} for i in range(20000)
    ]
    out = aggregate_rows_per_identity(
        rows, identity_columns=["k"], preserve_first_columns=None, allow_blank_identity_values=False
    )
    assert len(out[0][AGGREGATE_OBSERVED_VALUES]["v"]) == 20000
