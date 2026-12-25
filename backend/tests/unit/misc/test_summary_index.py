import uuid

from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_index import (
    build_summary_index,
    render_summary_index,
)


def _request() -> HistorySummaryRequest:
    return HistorySummaryRequest(
        start="2020-08-01T00:00:00Z",
        end="2022-07-31T23:59:59Z",
        anchor_property="gp",
        group_by=["teammarket"],
        windows=[
            {"key": "2020-21", "start": "2020-08-01T00:00:00Z", "end": "2021-07-31T23:59:59Z"},
            {"key": "2021-22", "start": "2021-08-01T00:00:00Z", "end": "2022-07-31T23:59:59Z"},
        ],
        projection={
            "measures": [
                "entity_count",
                "window_entity_count",
                "group_count",
                "observation_count",
                "group_change_count",
            ]
        },
    )


def test_summary_index_renders_declarative_measures_for_visible_owners() -> None:
    first = uuid.uuid4()
    second = uuid.uuid4()
    index = build_summary_index(
        {
            first: [
                {
                    "window": "2020-21",
                    "group": {"teammarket": "A"},
                    "observation_count": 10,
                },
                {
                    "window": "2021-22",
                    "group": {"teammarket": "B"},
                    "observation_count": 11,
                },
            ],
            second: [
                {
                    "window": "2020-21",
                    "group": {"teammarket": "A"},
                    "observation_count": 9,
                }
            ],
        },
        _request(),
    )

    rendered = render_summary_index(index, _request(), {first, second})
    assert rendered["measures"] == {
        "entity_count": 2,
        "window_entity_count": 3,
        "group_count": 2,
        "observation_count": 30,
        "group_change_count": 1,
    }
    assert rendered["available_windows"] == ["2020-21", "2021-22"]


def test_summary_index_applies_visibility_before_counts() -> None:
    first = uuid.uuid4()
    hidden = uuid.uuid4()
    index = build_summary_index(
        {
            first: [{"window": "2020-21", "group": {"teammarket": "A"}, "observation_count": 2}],
            hidden: [{"window": "2020-21", "group": {"teammarket": "B"}, "observation_count": 8}],
        },
        _request(),
    )

    rendered = render_summary_index(index, _request(), {first})
    assert rendered["measures"]["entity_count"] == 1
    assert rendered["measures"]["observation_count"] == 2
    assert rendered["windows"][0]["group_count"] == 1
