"""Registered CollegeFootballData and CollegeBasketballData source classes."""

from __future__ import annotations

from typing import Any, ClassVar

from backend.core.connectors.sources.college_sports_data.basketball_data_catalog import (
    _CBBD_STREAMS,
)
from backend.core.connectors.sources.college_sports_data.config import (
    _normalize_year,
    _optional_bool,
    _optional_enum,
    _optional_float,
    _optional_int,
    _optional_int_values,
    _optional_str,
    _optional_str_values,
)
from backend.core.connectors.sources.college_sports_data.contracts import (
    _CBBD_BASE_URL,
    _CBBD_DEFAULT_STREAMS,
    _CBBD_DOCS_URL,
    _CBBD_GAME_STATUSES,
    _CBBD_POLL_TYPES,
    _CBBD_SEASON_TYPES,
    _CFBD_BASE_URL,
    _CFBD_CLASSIFICATIONS,
    _CFBD_DEFAULT_STREAMS,
    _CFBD_DOCS_URL,
    _CFBD_RECRUIT_CLASSIFICATIONS,
    _CFBD_SEASON_TYPES,
    _MAX_DEFAULT_RECORDS,
    _MAX_REQUESTS_PER_STREAM,
)
from backend.core.connectors.sources.college_sports_data.football_data_catalog import _CFBD_STREAMS
from backend.core.connectors.sources.college_sports_data.schema import _PARTITION_SCHEMA
from backend.core.connectors.sources.college_sports_data.source import _CollegeSportsDataSource
from backend.core.connectors.sources.registry import SourceRegistry


@SourceRegistry.register
class CollegeFootballDataSource(_CollegeSportsDataSource):
    """CollegeFootballData.com read-only API source.

    ``config.streams`` contains short stream keys from the OpenAPI-backed
    catalog above. Omit it to land teams, conferences, and venues.
    Credentials require a CFBD bearer API key.
    """

    connector_type: ClassVar[str] = "college_football_data"
    SCOPE_FIELDS: ClassVar[list[str]] = ["streams", "year", "team", "conference", "week"]
    _BASE_URL = _CFBD_BASE_URL
    _DISPLAY_NAME = "CollegeFootballData.com"
    _DOCUMENTATION_URL = _CFBD_DOCS_URL
    _STREAMS = _CFBD_STREAMS
    _DEFAULT_STREAMS = _CFBD_DEFAULT_STREAMS
    _CHECK_STREAM_KEY = "teams"
    _FEATURE_RATE_LIMIT_NOTES = (
        "CollegeFootballData.com keys are metered by monthly access tier. "
        "Default syncs snapshot a small core catalog once per day."
    )

    _CONFIG_SCHEMA: ClassVar[dict[str, Any]] = {
        "type": "object",
        "properties": {
            "streams": {
                "type": "array",
                "items": {"type": "string", "enum": [stream.key for stream in _CFBD_STREAMS]},
                "title": "Streams",
                "description": (
                    "Optional stream names. Defaults to teams, conferences, venues. "
                    "Available: " + ", ".join(stream.key for stream in _CFBD_STREAMS) + "."
                ),
            },
            "year": {
                "type": "integer",
                "minimum": 1869,
                "maximum": 2100,
                "title": "Season year",
                "description": "Required for streams that cannot return an unbounded history.",
            },
            "week": {"type": "integer", "minimum": 1, "maximum": 30, "title": "Week"},
            "season_type": {
                "type": "string",
                "enum": list(_CFBD_SEASON_TYPES),
                "title": "Season type",
            },
            "classification": {
                "type": "string",
                "enum": list(_CFBD_CLASSIFICATIONS),
                "title": "Division classification",
            },
            "team": {
                "type": "string",
                "title": "Team filter",
                "description": (
                    "Optional team filter. Required for football recruiting_players "
                    "when Season year is blank."
                ),
            },
            "conference": {"type": "string", "title": "Conference filter"},
            "category": {"type": "string", "title": "Stat category"},
            "position": {"type": "string", "title": "Player position"},
            "state": {"type": "string", "title": "Recruiting state"},
            "recruit_classification": {
                "type": "string",
                "enum": list(_CFBD_RECRUIT_CLASSIFICATIONS),
                "title": "Recruiting classification",
                "description": "Optional recruit type for recruiting_players.",
            },
            "player_id": {"type": "string", "title": "Player ID"},
            "game_id": {"type": "integer", "minimum": 1, "title": "Game ID"},
            "threshold": {"type": "number", "title": "PPA threshold"},
            "exclude_garbage_time": {
                "type": "boolean",
                "title": "Exclude garbage time",
            },
            "first_name": {"type": "string", "title": "Coach first name"},
            "last_name": {"type": "string", "title": "Coach last name"},
            "min_year": {"type": "integer", "minimum": 1869, "maximum": 2100, "title": "Min year"},
            "max_year": {"type": "integer", "minimum": 1869, "maximum": 2100, "title": "Max year"},
            "start_week": {"type": "integer", "minimum": 1, "maximum": 30, "title": "Start week"},
            "end_week": {"type": "integer", "minimum": 1, "maximum": 30, "title": "End week"},
            "partitions": _PARTITION_SCHEMA,
            "auto_partition": {
                "type": "boolean",
                "default": True,
                "title": "Auto-discover partitions",
                "description": (
                    "When enabled, Lodge reads provider discovery endpoints such as historical "
                    "Elo ratings, recruiting team rankings, teams, conferences, and calendar "
                    "weeks to build legal request slices."
                ),
            },
            "max_requests_per_stream": {
                "type": "integer",
                "default": _MAX_REQUESTS_PER_STREAM,
                "minimum": 1,
                "maximum": 2000,
                "title": "Max requests per stream",
            },
            "max_records_per_stream": {
                "type": "integer",
                "default": _MAX_DEFAULT_RECORDS,
                "minimum": 1,
                "maximum": 50000,
                "title": "Max records per stream",
            },
            "materialize_tables": {
                "type": "boolean",
                "default": True,
                "title": "Materialize as DataTables",
            },
        },
    }

    def _normalize_config(self, config: dict[str, Any]) -> dict[str, Any]:
        return {
            "year": _normalize_year(config.get("year"), field="config.year"),
            "week": _optional_int(config, "week"),
            "season_type": _optional_enum(config, "season_type", _CFBD_SEASON_TYPES),
            "classification": _optional_enum(config, "classification", _CFBD_CLASSIFICATIONS),
            "team": _optional_str(config, "team"),
            "conference": _optional_str(config, "conference"),
            "category": _optional_str(config, "category"),
            "position": _optional_str(config, "position"),
            "state": _optional_str(config, "state"),
            "recruit_classification": _optional_enum(
                config, "recruit_classification", _CFBD_RECRUIT_CLASSIFICATIONS
            ),
            "player_id": _optional_str(config, "player_id"),
            "game_id": _optional_int(config, "game_id"),
            "threshold": _optional_float(config, "threshold"),
            "exclude_garbage_time": _optional_bool(config, "exclude_garbage_time"),
            "first_name": _optional_str(config, "first_name"),
            "last_name": _optional_str(config, "last_name"),
            "min_year": _optional_int(config, "min_year"),
            "max_year": _optional_int(config, "max_year"),
            "start_week": _optional_int(config, "start_week"),
            "end_week": _optional_int(config, "end_week"),
            "year_values": _optional_int_values(
                config, "year_values", field="config.partitions.years", minimum=1869, maximum=2100
            ),
            "week_values": _optional_int_values(
                config, "week_values", field="config.partitions.weeks", minimum=1, maximum=30
            ),
            "team_values": _optional_str_values(
                config, "team_values", field="config.partitions.teams"
            ),
            "conference_values": _optional_str_values(
                config, "conference_values", field="config.partitions.conferences"
            ),
            "player_id_values": _optional_str_values(
                config, "player_id_values", field="config.partitions.player_ids"
            ),
            "game_id_values": _optional_int_values(
                config,
                "game_id_values",
                field="config.partitions.game_ids",
                minimum=1,
                maximum=999_999_999,
            ),
        }


@SourceRegistry.register
class CollegeBasketballDataSource(_CollegeSportsDataSource):
    """CollegeBasketballData.com read-only API source.

    ``config.streams`` contains short stream keys from the OpenAPI-backed
    catalog above. Omit it to land teams, conferences, venues, and games
    for the configured season. Credentials require a CBBD bearer API key.
    """

    connector_type: ClassVar[str] = "college_basketball_data"
    SCOPE_FIELDS: ClassVar[list[str]] = [
        "streams",
        "year",
        "season",
        "team",
        "conference",
        "week",
    ]
    _BASE_URL = _CBBD_BASE_URL
    _DISPLAY_NAME = "CollegeBasketballData.com"
    _DOCUMENTATION_URL = _CBBD_DOCS_URL
    _STREAMS = _CBBD_STREAMS
    _DEFAULT_STREAMS = _CBBD_DEFAULT_STREAMS
    _CHECK_STREAM_KEY = "teams"
    _FEATURE_RATE_LIMIT_NOTES = (
        "CollegeBasketballData.com keys are metered by access tier. "
        "Default syncs snapshot a small core catalog once per day."
    )

    _CONFIG_SCHEMA: ClassVar[dict[str, Any]] = {
        "type": "object",
        "properties": {
            "streams": {
                "type": "array",
                "items": {"type": "string", "enum": [stream.key for stream in _CBBD_STREAMS]},
                "title": "Streams",
                "description": (
                    "Optional stream names. Defaults to teams, conferences, venues, games. "
                    "Available: " + ", ".join(stream.key for stream in _CBBD_STREAMS) + "."
                ),
            },
            "season": {
                "type": "integer",
                "minimum": 1896,
                "maximum": 2100,
                "title": "Season",
            },
            "year": {
                "type": "integer",
                "minimum": 1896,
                "maximum": 2100,
                "title": "Recruiting or draft year",
            },
            "week": {"type": "integer", "minimum": 1, "maximum": 30, "title": "Week"},
            "season_type": {
                "type": "string",
                "enum": list(_CBBD_SEASON_TYPES),
                "title": "Season type",
            },
            "status": {
                "type": "string",
                "enum": list(_CBBD_GAME_STATUSES),
                "title": "Game status",
            },
            "poll_type": {
                "type": "string",
                "enum": list(_CBBD_POLL_TYPES),
                "title": "Poll type",
            },
            "team": {"type": "string", "title": "Team filter"},
            "conference": {"type": "string", "title": "Conference filter"},
            "position": {"type": "string", "title": "Player position"},
            "draft_team": {"type": "string", "title": "Draft team"},
            "source_team": {"type": "string", "title": "Source team"},
            "destination_team": {"type": "string", "title": "Destination team"},
            "source_conference": {"type": "string", "title": "Source conference"},
            "destination_conference": {"type": "string", "title": "Destination conference"},
            "shooting_plays_only": {
                "type": "boolean",
                "title": "Shooting plays only",
            },
            "tournament": {"type": "string", "title": "Tournament filter"},
            "start_date_range": {
                "type": "string",
                "title": "Start date/time",
                "description": "ISO 8601 timestamp sent as startDateRange.",
            },
            "end_date_range": {
                "type": "string",
                "title": "End date/time",
                "description": "ISO 8601 timestamp sent as endDateRange.",
            },
            "partitions": _PARTITION_SCHEMA,
            "auto_partition": {
                "type": "boolean",
                "default": True,
                "title": "Auto-discover partitions",
                "description": (
                    "When enabled, Lodge reads provider discovery endpoints such as games, "
                    "teams, and conferences to build legal request slices."
                ),
            },
            "max_requests_per_stream": {
                "type": "integer",
                "default": _MAX_REQUESTS_PER_STREAM,
                "minimum": 1,
                "maximum": 2000,
                "title": "Max requests per stream",
            },
            "max_records_per_stream": {
                "type": "integer",
                "default": _MAX_DEFAULT_RECORDS,
                "minimum": 1,
                "maximum": 50000,
                "title": "Max records per stream",
            },
            "materialize_tables": {
                "type": "boolean",
                "default": True,
                "title": "Materialize as DataTables",
            },
        },
    }

    def _normalize_config(self, config: dict[str, Any]) -> dict[str, Any]:
        return {
            "season": _normalize_year(config.get("season"), field="config.season", minimum=1896),
            "year": _normalize_year(config.get("year"), field="config.year", minimum=1896),
            "week": _optional_int(config, "week"),
            "season_type": _optional_enum(config, "season_type", _CBBD_SEASON_TYPES),
            "status": _optional_enum(config, "status", _CBBD_GAME_STATUSES),
            "poll_type": _optional_enum(config, "poll_type", _CBBD_POLL_TYPES),
            "team": _optional_str(config, "team"),
            "conference": _optional_str(config, "conference"),
            "position": _optional_str(config, "position"),
            "draft_team": _optional_str(config, "draft_team"),
            "source_team": _optional_str(config, "source_team"),
            "destination_team": _optional_str(config, "destination_team"),
            "source_conference": _optional_str(config, "source_conference"),
            "destination_conference": _optional_str(config, "destination_conference"),
            "shooting_plays_only": _optional_bool(config, "shooting_plays_only"),
            "tournament": _optional_str(config, "tournament"),
            "start_date_range": _optional_str(config, "start_date_range"),
            "end_date_range": _optional_str(config, "end_date_range"),
            "season_values": _optional_int_values(
                config,
                "season_values",
                field="config.partitions.seasons",
                minimum=1896,
                maximum=2100,
            ),
            "year_values": _optional_int_values(
                config, "year_values", field="config.partitions.years", minimum=1896, maximum=2100
            ),
            "week_values": _optional_int_values(
                config, "week_values", field="config.partitions.weeks", minimum=1, maximum=30
            ),
            "team_values": _optional_str_values(
                config, "team_values", field="config.partitions.teams"
            ),
            "conference_values": _optional_str_values(
                config, "conference_values", field="config.partitions.conferences"
            ),
            "player_id_values": _optional_str_values(
                config, "player_id_values", field="config.partitions.player_ids"
            ),
            "game_id_values": _optional_int_values(
                config,
                "game_id_values",
                field="config.partitions.game_ids",
                minimum=1,
                maximum=999_999_999,
            ),
        }
