"""Configuration exposed by the ESPN connector."""

from backend.core.connectors.sources.espn.config import (
    DEFAULT_GAMES_TABLE_NAME,
    DEFAULT_PLAYS_TABLE_NAME,
    MAX_DATE_SPAN_DAYS,
    MAX_SEASONS_PER_SYNC,
)
from backend.core.connectors.sources.espn.leagues import DEFAULT_LEAGUE, LEAGUE_PATTERN
from backend.core.connectors.sources.spec import ConfigSpec

#: Leagues offered in the form. Any other ``sport/league`` path ESPN serves
#: for these sports is accepted too.
SUGGESTED_LEAGUES = (
    "basketball/mens-college-basketball",
    "basketball/womens-college-basketball",
    "basketball/nba",
    "basketball/wnba",
    "football/college-football",
    "football/nfl",
    "baseball/mlb",
    "baseball/college-baseball",
    "hockey/nhl",
    "soccer/eng.1",
    "soccer/usa.1",
)


def _table(title: str, description: str, default: str | None = None) -> dict:
    field = {"type": "string", "title": title, "description": description}
    if default is not None:
        field["default"] = default
    return field


def espn_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="ESPN",
        documentation_url="https://site.api.espn.com",
        config_schema={
            "type": "object",
            "required": ["seed_mode"],
            "properties": {
                "league": {
                    "type": "string",
                    "default": DEFAULT_LEAGUE,
                    "pattern": LEAGUE_PATTERN,
                    "title": "League",
                    "description": (
                        "The ESPN sport and league, as in its web address, for example "
                        f"{', '.join(SUGGESTED_LEAGUES)}. Any basketball, football, "
                        "baseball, hockey or soccer league ESPN serves works."
                    ),
                },
                "seed_mode": {
                    "type": "string",
                    "enum": ["list", "datatable", "dates", "season"],
                    "default": "list",
                    "title": "What to load",
                    "description": (
                        "'season' loads everything ESPN has for the seasons below: every "
                        "team, roster and game. 'list' loads the event ids below. "
                        "'datatable' reads event ids from a column of a table in this "
                        "project. 'dates' loads every final game ESPN lists between two dates, "
                        "however many: one connector holds a whole season. Syncing again "
                        "with other dates adds to the same tables."
                    ),
                },
                "seasons": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Seasons",
                    "description": (
                        "Required for 'season'. ESPN season years, for example 2024 for "
                        "2023-24 college basketball or the 2024 NFL season, or 'current'. "
                        f"At most {MAX_SEASONS_PER_SYNC} per sync."
                    ),
                },
                "load_games": {
                    "type": "boolean",
                    "default": True,
                    "title": "Load games",
                    "description": (
                        "For 'season'. Turn off to read only teams and rosters, "
                        "which takes minutes instead of a quarter hour or more."
                    ),
                },
                "seed_items": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "ESPN event ids",
                    "description": (
                        "Required for 'list'. The number in an ESPN game "
                        "link, for example the 401638610 in .../game/_/gameId/401638610."
                    ),
                },
                "seed_datatable_id": {
                    "type": "string",
                    "title": "Games table",
                    "description": "Required for 'datatable'. A table in this project.",
                },
                "seed_column": {
                    "type": "string",
                    "title": "Event id column",
                    "description": "Required for 'datatable'. The column of ESPN event ids.",
                },
                "start_date": {
                    "type": "string",
                    "format": "date",
                    "title": "First day",
                    "description": (
                        "Required for 'dates'. The first game day, for example 2026-11-03."
                    ),
                },
                "end_date": {
                    "type": "string",
                    "format": "date",
                    "title": "Last day",
                    "description": (
                        "Required for 'dates'. The last game day, included. "
                        f"At most {MAX_DATE_SPAN_DAYS} days after the first."
                    ),
                },
                "scoreboard_group": {
                    "type": "string",
                    "title": "Scoreboard group",
                    "description": (
                        "Optional, for 'dates'. ESPN's group number for the games to list. "
                        "College basketball defaults to all of Division I (50) and college "
                        "football to FBS (80). FCS is 81."
                    ),
                },
                "include_plays": {
                    "type": "boolean",
                    "default": True,
                    "title": "Play-by-play",
                    "description": "Write every play of each game. ESPN has none for soccer.",
                },
                "incomplete_games": {
                    "type": "string",
                    "enum": ["fail", "skip"],
                    "title": "Games ESPN cannot fully provide",
                    "description": (
                        "'fail' writes nothing when any game lacks a requested table. "
                        "'skip' writes the rest and lists each skipped game and why. "
                        "Defaults to 'fail', and to 'skip' for 'season', since every "
                        "season has games ESPN never fully filed."
                    ),
                },
                "output_table_name": _table(
                    "Plays table name", "One row per play.", DEFAULT_PLAYS_TABLE_NAME
                ),
                "games_table_name": _table(
                    "Games table name", "One row per game: teams, final score, venue and date.",
                    DEFAULT_GAMES_TABLE_NAME,
                ),
                "teams_table_name": _table(
                    "Teams table name", "Optional. Upsert teams seen in fetched games."
                ),
                "player_stats_table_name": _table(
                    "Player stats table name",
                    "Optional. Each player's box score, one row per player and stat.",
                ),
                "team_seasons_table_name": _table(
                    "Team seasons table name",
                    "Optional, for 'season'. Each team per season: names, logo, venue, "
                    "and its conference or division that season.",
                ),
                "rosters_table_name": _table(
                    "Rosters table name",
                    "Optional. Who was on each team in the season, one row per "
                    "athlete, with hometown and date of birth. Jersey, position, class, "
                    "height and weight are ESPN's current values, dated by current_as_of.",
                ),
                "win_probability_table_name": _table(
                    "Win probability table name",
                    "Optional. ESPN's home win chance after each play.",
                ),
                "video_id": {
                    "type": "string",
                    "title": "Game video",
                    "description": (
                        "Optional. The project video of the game, written on its row "
                        "in the games table. Needs exactly one listed game."
                    ),
                },
            },
        },
        credentials_schema={"type": "object", "properties": {}},
        features={
            "supports_check_connection": True,
            "supports_incremental": False,
            "default_state_mode": "internal",
            "trigger_modes": ["manual", "scheduled"],
        },
    )
