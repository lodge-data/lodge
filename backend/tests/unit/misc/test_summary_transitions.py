"""The transitions projection: outcomes, tie-breaks, counts, pages and validation."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_index import build_summary_index
from backend.modules.ontology.timeseries.summary_transitions import render_summary_transitions

WINDOWS = [
    {"key": "s1", "start": "2022-08-01T00:00:00Z", "end": "2023-07-31T23:59:59Z"},
    {"key": "s2", "start": "2023-08-01T00:00:00Z", "end": "2024-07-31T23:59:59Z"},
    {"key": "s3", "start": "2024-08-01T00:00:00Z", "end": "2025-07-31T23:59:59Z"},
]
SHARE_BINS = [
    {"key": "low", "lt": 0.1},
    {"key": "high"},
]
ROLE_BINS = [
    {"key": "shrank", "lte": -0.02},
    {"key": "grew", "gte": 0.02},
    {"key": "steady"},
]


def _request(**transitions: Any) -> HistorySummaryRequest:
    return HistorySummaryRequest(
        start="2022-08-01T00:00:00Z",
        end="2025-07-31T23:59:59Z",
        anchor_property="season",
        group_by=["team"],
        timestamp_mode="none",
        value_fields=["first", "last"],
        windows=WINDOWS,
        projection={
            "transitions": {
                "dimension": "team",
                "sequence": {"start": "first_game", "end": "last_game"},
                "values": ["position", "share"],
                **transitions,
            }
        },
    )


def _stint(window: str, team: str, first: str | None, last: str | None, **values: Any):
    return {
        "window": window,
        "group": {"team": team},
        "observation_count": 1,
        "timestamps": [],
        "values": {
            "first_game": {"first": first, "last": first},
            "last_game": {"first": last, "last": last},
            **{name: {"first": value, "last": value} for name, value in values.items()},
        },
    }


def _ids(count: int) -> list[uuid.UUID]:
    return sorted((uuid.uuid4() for _ in range(count)), key=str)


def _render(summaries, request, readable=None):
    index = build_summary_index(summaries, request)
    names = (
        readable if readable is not None else {owner: f"E{n}" for n, owner in enumerate(summaries)}
    )
    return render_summary_transitions(index, request, names)


def _rows(result) -> list[dict[str, Any]]:
    return [dict(zip(result["row_columns"], row, strict=True)) for row in result["rows"]]


def test_moves_stays_arrivals_departures_and_unsequenced_pairs_are_distinct() -> None:
    mover, stayer, arrival, departure, overlap = _ids(5)
    summaries = {
        mover: [
            _stint("s1", "A", "2022-11-01", "2023-03-01", position="G", share=0.2),
            _stint("s2", "B", "2023-11-01", "2024-03-01", position="F", share=0.3),
        ],
        stayer: [
            _stint("s1", "A", "2022-11-01", "2023-03-01", position="C", share=0.1),
            _stint("s2", "A", "2023-11-01", "2024-03-01", position="C", share=0.1),
        ],
        arrival: [_stint("s2", "B", "2023-11-01", "2024-03-01", position="G", share=0.05)],
        departure: [_stint("s1", "B", "2022-11-01", "2023-03-01", position="G", share=0.05)],
        # The earlier membership ends after the later one starts: neither a move nor a stay.
        overlap: [
            _stint("s1", "A", "2022-11-01", "2023-12-01", position="F", share=0.4),
            _stint("s2", "B", "2023-11-01", "2024-03-01", position="F", share=0.4),
        ],
    }
    result = _render(summaries, _request())

    assert result["pairs"][0] == {
        "from": "s1",
        "to": "s2",
        "moved": 1,
        "stayed": 1,
        "unsequenced": 1,
        "departed": 1,
        "arrived": 1,
    }
    assert result["pairs"][1] == {
        "from": "s2",
        "to": "s3",
        "moved": 0,
        "stayed": 0,
        "unsequenced": 0,
        "departed": 4,
        "arrived": 0,
    }
    rows = _rows(result)
    assert [(row["entity_id"], row["outcome"]) for row in rows] == [(str(mover), "moved")]
    assert rows[0] | {"name": None} == {
        "entity_id": str(mover),
        "name": None,
        "from_window": 0,
        "to_window": 1,
        "outcome": "moved",
        "from_group": "A",
        "to_group": "B",
        "from_values": ["G", 0.2],
        "to_values": ["F", 0.3],
        "prior_values": None,
    }
    assert result["row_count"] == 1 and result["has_more"] is False


def test_several_groups_in_one_window_compare_where_it_ended_with_where_it_began() -> None:
    (entity,) = _ids(1)
    summaries = {
        entity: [
            # Two teams in s1: B joined later in the season, so B is where s1 ended.
            _stint("s1", "B", "2023-01-15", "2023-03-01", position="G", share=0.25),
            _stint("s1", "A", "2022-11-01", "2023-01-01", position="G", share=0.15),
            # Two teams in s2: C first, then B again.
            _stint("s2", "C", "2023-11-01", "2023-12-20", position="G", share=0.3),
            _stint("s2", "B", "2024-01-10", "2024-03-01", position="G", share=0.35),
        ]
    }
    result = _render(summaries, _request(rows="all"))
    rows = _rows(result)

    assert [(r["from_window"], r["to_window"], r["from_group"], r["to_group"]) for r in rows] == [
        (0, 0, "A", "B"),
        (0, 1, "B", "C"),
        (1, 1, "C", "B"),
    ]
    assert rows[1]["from_values"] == ["G", 0.25]
    assert result["within"] == [
        {"window": "s1", "moved": 1},
        {"window": "s2", "moved": 1},
        {"window": "s3", "moved": 0},
    ]
    assert result["pairs"][0]["moved"] == 1
    assert result["membership_counts"] == [[0, [], 2, 1], [1, [], 2, 1]]


def test_tied_starts_break_on_end_then_on_the_group_value() -> None:
    (entity,) = _ids(1)
    summaries = {
        entity: [
            _stint("s1", "Z", "2022-11-01", "2023-01-01", position="G", share=0.1),
            _stint("s1", "Y", "2022-11-01", "2023-01-01", position="G", share=0.2),
            _stint("s2", "Q", "2023-11-01", "2024-01-01", position="G", share=0.3),
        ]
    }
    rows = _rows(_render(summaries, _request(rows="all")))

    # Identical bounds: "Y" sorts before "Z", so Z is the last s1 membership.
    assert [(r["from_group"], r["to_group"]) for r in rows] == [("Z", "Q")]
    assert rows[0]["from_values"] == ["G", 0.1]


def test_missing_bounds_sort_first_and_never_sequence_a_move() -> None:
    (entity,) = _ids(1)
    summaries = {
        entity: [
            _stint("s1", "A", "2022-11-01", "2023-01-01", position="G", share=0.1),
            _stint("s1", "B", None, "", position="G", share=0.2),
            _stint("s2", "C", "2023-11-01", "2024-01-01", position="G", share=0.3),
        ]
    }
    result = _render(summaries, _request(rows="all"))

    # B has no start, so it sorts first; A ends s1 and moves to C. B to A has no
    # end on B, so the within-window change is not sequenced.
    assert result["within"][0]["moved"] == 0
    assert [(r["from_group"], r["to_group"]) for r in _rows(result)] == [("A", "C")]


def test_counts_bin_values_and_changes_against_the_preceding_window() -> None:
    first, second, third = _ids(3)
    summaries = {
        first: [
            _stint("s1", "A", "2022-11-01", "2023-03-01", position="G", share=0.05),
            _stint("s2", "A", "2023-11-01", "2024-03-01", position="G", share=0.07),
            _stint("s3", "B", "2024-11-01", "2025-03-01", position="G", share=0.2),
        ],
        second: [
            _stint("s1", "A", "2022-11-01", "2023-03-01", position="G", share=0.3),
            _stint("s2", "A", "2023-11-01", "2024-03-01", position="G", share=0.1),
            _stint("s3", "A", "2024-11-01", "2025-03-01", position="G", share=0.1),
        ],
        third: [
            _stint("s2", "C", "2023-11-01", "2024-03-01", position="F", share=None),
            _stint("s3", "C", "2024-11-01", "2025-03-01", position="F", share=0.5),
        ],
    }
    request = _request(
        rows="moves",
        count_by=[
            {"field": "position"},
            {"field": "share", "bins": SHARE_BINS},
            {"field": "share", "change": True, "bins": ROLE_BINS},
        ],
    )
    result = _render(summaries, request)

    assert result["count_by"] == ["position", "share", "share:change"]
    assert result["counts"] == [
        [0, ["G", "high", None], 1, 0, 1, 0, 0],
        [0, ["G", "low", None], 1, 0, 1, 0, 0],
        [1, ["F", None, None], 1, 0, 1, 0, 0],
        [1, ["G", "high", "shrank"], 1, 0, 1, 0, 0],
        [1, ["G", "low", "grew"], 1, 1, 0, 0, 0],
    ]
    (row,) = _rows(result)
    assert (row["from_group"], row["to_group"]) == ("A", "B")
    assert row["prior_values"] == ["G", 0.05]


def test_a_bin_boundary_is_inclusive_only_where_the_bin_says_so() -> None:
    shrank, grew, steady = _ids(3)
    # Exactly representable shares, so each change lands on a boundary exactly.
    shares = {shrank: (0.5, 0.25), grew: (0.25, 0.5), steady: (0.5, 0.5)}
    summaries = {
        owner: [
            _stint("s1", "A", "2022-11-01", "2023-03-01", position="G", share=before),
            _stint("s2", "A", "2023-11-01", "2024-03-01", position="G", share=after),
            _stint("s3", "A", "2024-11-01", "2025-03-01", position="G", share=after),
        ]
        for owner, (before, after) in shares.items()
    }
    bins = [
        {"key": "shrank", "lte": -0.25},
        {"key": "grew", "gte": 0.25},
        {"key": "edge-exclusive", "gt": -0.25, "lt": 0.25},
    ]
    request = _request(rows="none", count_by=[{"field": "share", "change": True, "bins": bins}])
    counts = {
        (pair, tuple(keys)): present
        for pair, keys, present, *_ in _render(summaries, request)["counts"]
    }

    assert counts == {
        (0, (None,)): 3,
        (1, ("shrank",)): 1,
        (1, ("grew",)): 1,
        (1, ("edge-exclusive",)): 1,
    }


def test_rows_page_by_cursor_without_dropping_or_repeating_any_row() -> None:
    owners = _ids(7)
    summaries = {
        owner: [
            _stint("s1", f"A{n}", "2022-11-01", "2023-03-01", position="G", share=0.1),
            _stint("s2", f"B{n}", "2023-11-01", "2024-03-01", position="G", share=0.1),
            _stint("s3", f"C{n}", "2024-11-01", "2025-03-01", position="G", share=0.1),
        ]
        for n, owner in enumerate(owners)
    }
    seen: list[list[Any]] = []
    cursor = None
    pages = 0
    while True:
        result = _render(summaries, _request(limit=3, cursor=cursor))
        assert result["row_count"] == 14
        seen.extend(result["rows"])
        pages += 1
        if not result["has_more"]:
            assert result["next_cursor"] is None
            break
        cursor = result["next_cursor"]
        assert len(result["rows"]) == 3
    assert pages == 5
    assert len(seen) == 14
    assert len({(row[0], row[2], row[3]) for row in seen}) == 14


def test_unreadable_entities_are_absent_from_rows_and_counts() -> None:
    visible, hidden = _ids(2)
    summaries = {
        owner: [
            _stint("s1", "A", "2022-11-01", "2023-03-01", position="G", share=0.1),
            _stint("s2", "B", "2023-11-01", "2024-03-01", position="G", share=0.1),
        ]
        for owner in (visible, hidden)
    }
    result = _render(summaries, _request(), readable={visible: "Visible"})

    assert result["pairs"][0]["moved"] == 1
    assert [row[0] for row in result["rows"]] == [str(visible)]
    assert result["rows"][0][1] == "Visible"


def test_empty_windows_render_zero_outcomes() -> None:
    result = _render({}, _request(count_by=[{"field": "team"}]))

    assert [pair["moved"] + pair["arrived"] + pair["departed"] for pair in result["pairs"]] == [
        0,
        0,
    ]
    assert result["counts"] == [] and result["rows"] == [] and result["has_more"] is False


def test_a_count_grouping_past_its_bound_is_refused_not_truncated(monkeypatch) -> None:
    from backend.modules.ontology.timeseries import summary_transitions

    monkeypatch.setattr(summary_transitions, "MAX_TRANSITION_COUNT_TUPLES", 2)
    owners = _ids(3)
    summaries = {
        owner: [
            _stint("s1", "A", "2022-11-01", "2023-03-01", position="G", share=n / 10),
            _stint("s2", "A", "2023-11-01", "2024-03-01", position="G", share=n / 10),
        ]
        for n, owner in enumerate(owners)
    }
    with pytest.raises(ValueError, match="above the 2 limit"):
        _render(summaries, _request(count_by=[{"field": "share"}]))


def test_without_a_sequence_memberships_order_by_observation_time() -> None:
    (entity,) = _ids(1)
    request = HistorySummaryRequest(
        start="2022-08-01T00:00:00Z",
        end="2024-07-31T23:59:59Z",
        anchor_property="season",
        group_by=["team"],
        timestamp_mode="bounds",
        windows=WINDOWS[:2],
        projection={"transitions": {"dimension": "team", "rows": "all"}},
    )

    def row(window, team, first, last):
        return {
            "window": window,
            "group": {"team": team},
            "observation_count": 2,
            "timestamps": [first, last],
            "values": {},
        }

    summaries = {
        entity: [
            row("s1", "B", "2023-01-10T00:00:00+00:00", "2023-03-01T00:00:00+00:00"),
            row("s1", "A", "2022-10-01T00:00:00+00:00", "2022-12-01T00:00:00+00:00"),
            row("s2", "C", "2023-10-01T00:00:00+00:00", "2024-03-01T00:00:00+00:00"),
        ]
    }
    rows = _rows(_render(summaries, request))

    assert [(r["from_group"], r["to_group"]) for r in rows] == [("A", "B"), ("B", "C")]


def test_measures_only_projections_keep_their_shape_identity() -> None:
    request = HistorySummaryRequest(
        start="2022-08-01T00:00:00Z",
        end="2024-07-31T23:59:59Z",
        anchor_property="season",
        projection={"measures": ["entity_count"]},
    )

    assert request.projection is not None
    assert request.projection.shape_key() == request.projection.model_dump(
        mode="json", exclude={"transitions"}
    )


def test_render_options_do_not_change_the_materialized_shape() -> None:
    base = _request()
    paged = _request(rows="all", limit=5, count_by=[{"field": "team"}], cursor=None)

    assert base.projection is not None and paged.projection is not None
    assert base.projection.shape_key() == paged.projection.shape_key()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"windows": WINDOWS[:1]}, "at least two"),
        ({"windows": [WINDOWS[1], WINDOWS[0]]}, "ascending start order"),
        ({"group_by": ["season"]}, "one of group_by"),
        ({"value_fields": ["last"]}, "first and last"),
        ({"transitions": {"dimension": "team", "count_by": [{"field": "points"}]}}, "count_by"),
        ({"transitions": {"dimension": "team", "values": ["x", "x"]}}, "unique"),
        ({"transitions": {"dimension": "team", "cursor": "nope"}}, "cursor is malformed"),
        ({"transitions": {"dimension": "team", "limit": 25_001}}, "less than or equal"),
        (
            {
                "transitions": {
                    "dimension": "team",
                    "values": ["share"],
                    "count_by": [{"field": "share", "change": True}],
                }
            },
            "requires bins",
        ),
        (
            {
                "transitions": {
                    "dimension": "team",
                    "values": ["share"],
                    "count_by": [{"field": "share", "bins": [{"key": "x", "gt": 1, "lt": 1}]}],
                }
            },
            "contains no value",
        ),
        ({"transitions": {"dimension": "team"}, "timestamp_mode": "none"}, "timestamp_mode"),
    ],
)
def test_invalid_transition_requests_are_refused_with_the_reason(change, message) -> None:
    transitions = change.pop(
        "transitions",
        {
            "dimension": "team",
            "sequence": {"start": "first_game", "end": "last_game"},
        },
    )
    body = {
        "start": "2022-08-01T00:00:00Z",
        "end": "2025-07-31T23:59:59Z",
        "anchor_property": "season",
        "group_by": ["team"],
        "timestamp_mode": "none" if "sequence" in transitions else "bounds",
        "windows": WINDOWS,
        **change,
        "projection": {"transitions": transitions},
    }
    with pytest.raises(ValidationError, match=message):
        HistorySummaryRequest.model_validate(body)


def test_order_by_end_picks_the_membership_that_ended_last() -> None:
    (entity,) = _ids(1)
    summaries = {
        entity: [
            # B starts later but ends first (nested inside A's span).
            _stint("s1", "A", "2022-11-01", "2023-03-01", position="G", share=0.1),
            _stint("s1", "B", "2022-12-01", "2023-01-01", position="G", share=0.2),
            _stint("s2", "C", "2023-11-01", "2024-03-01", position="G", share=0.3),
        ]
    }
    by_start = _rows(_render(summaries, _request(rows="all")))
    by_end = _rows(_render(summaries, _request(rows="all", order_by="end")))

    assert [(r["from_group"], r["from_values"][1]) for r in by_start if r["to_window"] == 1] == [
        ("B", 0.2)
    ]
    assert [(r["from_group"], r["from_values"][1]) for r in by_end if r["to_window"] == 1] == [
        ("A", 0.1)
    ]
