"""Shared contracts and constants for college sports data connectors."""

from __future__ import annotations

from dataclasses import dataclass

from backend.core.connectors.sources.request_planner import RequestParam as QueryParam

_USER_AGENT = "Mozilla/5.0 (compatible; LodgeConnectorBot/1.0; +https://lodgelabs.ai)"
_MAX_DEFAULT_RECORDS = 3_000
_MAX_REQUESTS_PER_STREAM = 500

_CFBD_BASE_URL = "https://api.collegefootballdata.com"
_CBBD_BASE_URL = "https://api.collegebasketballdata.com"

_CFBD_DOCS_URL = "https://api.collegefootballdata.com/api/docs/?url=/api-docs.json"
_CBBD_DOCS_URL = "https://api.collegebasketballdata.com/"

_CFBD_SEASON_TYPES = (
    "regular",
    "postseason",
    "both",
    "allstar",
    "spring_regular",
    "spring_postseason",
)
_CFBD_CLASSIFICATIONS = ("fbs", "fcs", "ii", "iii")
_CFBD_RECRUIT_CLASSIFICATIONS = ("HighSchool", "JUCO", "PrepSchool")
_CBBD_SEASON_TYPES = ("postseason", "preseason", "regular")
_CBBD_GAME_STATUSES = ("scheduled", "in_progress", "final", "postponed", "cancelled")
_CBBD_POLL_TYPES = ("ap", "coaches")


class CollegeSportsDataConfigError(ValueError):
    """Operator-supplied connector config or credentials are invalid."""


@dataclass(frozen=True)
class CollegeSportsStreamSpec:
    key: str
    path: str
    table_name: str
    params: tuple[QueryParam, ...] = ()
    required_config: tuple[str, ...] = ()
    required_any_config: tuple[tuple[str, ...], ...] = ()
    auto_discover_config: tuple[str, ...] = ()


_ITERATION_CONFIG_KEYS = {
    "year": "year_values",
    "season": "season_values",
    "week": "week_values",
    "team": "team_values",
    "conference": "conference_values",
    "player_id": "player_id_values",
    "game_id": "game_id_values",
}

_PARTITION_ALIASES = {
    "year_values": "years",
    "season_values": "seasons",
    "week_values": "weeks",
    "team_values": "teams",
    "conference_values": "conferences",
    "player_id_values": "player_ids",
    "game_id_values": "game_ids",
}

_DISCOVER_YEAR = ("year",)
_DISCOVER_SEASON = ("season",)

_CFBD_DEFAULT_STREAMS = ("teams", "conferences", "venues")
_CBBD_DEFAULT_STREAMS = ("teams", "conferences", "venues", "games")
