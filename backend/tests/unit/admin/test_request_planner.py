from __future__ import annotations

from typing import Any, Mapping

import pytest

from backend.core.connectors.sources.request_planner import (
    RequestParam,
    RequestPartitionField,
    RequestPlanError,
    RequestPlanner,
    RequestPlanSpec,
    request_slicing_feature,
)

pytestmark = pytest.mark.unit


async def test_request_planner_expands_configured_partition_values() -> None:
    planner = RequestPlanner(
        config_values={"year_values": (2024, 2025), "team": "Texas"},
        list_config_keys={"year": "year_values"},
        max_requests=10,
    )

    plans = await planner.build(
        RequestPlanSpec(
            name="games",
            params=(RequestParam("year", "year"), RequestParam("team", "team")),
            required=("year",),
        )
    )

    assert plans == [
        {"year": 2024, "team": "Texas"},
        {"year": 2025, "team": "Texas"},
    ]


async def test_request_planner_discovers_missing_required_any_values() -> None:
    async def discover(
        field: str,
        spec: RequestPlanSpec,
        field_values: Mapping[str, tuple[Any, ...]],
        context: Any,
    ) -> tuple[str, ...]:
        assert spec.name == "team_stats"
        del field_values, context
        if field == "team":
            return ("Duke", "Kansas")
        return ()

    planner = RequestPlanner(
        config_values={"season": 2026},
        list_config_keys={},
        max_requests=10,
        discover_values=discover,
    )

    plans = await planner.build(
        RequestPlanSpec(
            name="team_stats",
            params=(RequestParam("season", "season"), RequestParam("team", "team")),
            required=("season",),
            required_any=(("team", "conference"),),
        )
    )

    assert plans == [
        {"season": 2026, "team": "Duke"},
        {"season": 2026, "team": "Kansas"},
    ]


async def test_request_planner_caps_request_fanout() -> None:
    planner = RequestPlanner(
        config_values={"year_values": (2024, 2025), "team_values": ("A", "B")},
        list_config_keys={"year": "year_values", "team": "team_values"},
        max_requests=3,
    )

    with pytest.raises(RequestPlanError, match="would make 4 requests"):
        await planner.build(
            RequestPlanSpec(
                name="fanout",
                params=(RequestParam("year", "year"), RequestParam("team", "team")),
                required=("year", "team"),
            )
        )


def test_request_slicing_feature_serializes_planner_metadata() -> None:
    feature = request_slicing_feature(
        streams=[
            RequestPlanSpec(
                name="team_stats",
                params=(RequestParam("season", "season"), RequestParam("team", "team")),
                required=("season",),
                required_any=(("team", "conference"),),
                auto_discover=("season",),
            )
        ],
        default_streams=["teams"],
        partition_fields=[
            RequestPartitionField("team", "teams", "Teams", discoverable=True),
        ],
        auto_partition_field="auto_partition",
        max_requests_field="max_requests_per_stream",
        max_records_field="max_records_per_stream",
        advanced_fields=["partitions", "auto_partition"],
        stream_table_names={"team_stats": "sports_team_stats"},
    )

    assert feature["enabled"] is True
    assert feature["stream_field"] == "streams"
    assert feature["default_streams"] == ["teams"]
    assert feature["partition_fields"][0] == {
        "config_key": "team",
        "list_key": "teams",
        "title": "Teams",
        "discoverable": True,
    }
    assert feature["streams"][0] == {
        "key": "team_stats",
        "title": "Team Stats",
        "table_name": "sports_team_stats",
        "params": [
            {"config_key": "season", "query_name": "season"},
            {"config_key": "team", "query_name": "team"},
        ],
        "required": ["season"],
        "required_any": [["team", "conference"]],
        "auto_discover": ["season"],
    }
