"""Config schema and request-slicing metadata for college sports data connectors."""

from __future__ import annotations

from typing import Any

from backend.core.connectors.sources.college_sports_data.contracts import (
    CollegeSportsStreamSpec,
)
from backend.core.connectors.sources.request_planner import (
    RequestPartitionField,
    RequestPlanSpec,
    request_slicing_feature,
)

_PARTITION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "title": "Partition values",
    "description": (
        "Optional values used to fan out requests when an endpoint requires "
        "a year, season, week, team, conference, player ID, or game ID."
    ),
    "properties": {
        "years": {
            "type": "array",
            "items": {"type": "string"},
            "title": "Years",
        },
        "seasons": {
            "type": "array",
            "items": {"type": "string"},
            "title": "Seasons",
        },
        "weeks": {
            "type": "array",
            "items": {"type": "string"},
            "title": "Weeks",
        },
        "teams": {
            "type": "array",
            "items": {"type": "string"},
            "title": "Teams",
        },
        "conferences": {
            "type": "array",
            "items": {"type": "string"},
            "title": "Conferences",
        },
        "player_ids": {
            "type": "array",
            "items": {"type": "string"},
            "title": "Player IDs",
        },
        "game_ids": {
            "type": "array",
            "items": {"type": "string"},
            "title": "Game IDs",
        },
    },
}

_REQUEST_SLICING_PARTITIONS = (
    RequestPartitionField("year", "years", "Years"),
    RequestPartitionField("season", "seasons", "Seasons"),
    RequestPartitionField("week", "weeks", "Weeks", discoverable=True),
    RequestPartitionField("team", "teams", "Teams", discoverable=True),
    RequestPartitionField("conference", "conferences", "Conferences", discoverable=True),
    RequestPartitionField("player_id", "player_ids", "Player IDs"),
    RequestPartitionField("game_id", "game_ids", "Game IDs"),
)
_REQUEST_SLICING_ADVANCED_FIELDS = (
    "partitions",
    "auto_partition",
    "max_requests_per_stream",
    "max_records_per_stream",
    "materialize_tables",
)


def _request_slicing_metadata(
    *,
    streams: tuple[CollegeSportsStreamSpec, ...],
    default_streams: tuple[str, ...],
) -> dict[str, Any]:
    plans = [
        RequestPlanSpec(
            name=stream.key,
            params=stream.params,
            required=stream.required_config,
            required_any=stream.required_any_config,
            auto_discover=stream.auto_discover_config,
        )
        for stream in streams
    ]
    return request_slicing_feature(
        streams=plans,
        default_streams=default_streams,
        partition_fields=_REQUEST_SLICING_PARTITIONS,
        auto_partition_field="auto_partition",
        max_requests_field="max_requests_per_stream",
        max_records_field="max_records_per_stream",
        advanced_fields=_REQUEST_SLICING_ADVANCED_FIELDS,
        stream_table_names={stream.key: stream.table_name for stream in streams},
    )
