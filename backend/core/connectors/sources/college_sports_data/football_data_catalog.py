"""CollegeFootballData.com endpoint catalog."""

from __future__ import annotations

from backend.core.connectors.sources.college_sports_data.contracts import (
    _DISCOVER_YEAR,
    CollegeSportsStreamSpec,
)
from backend.core.connectors.sources.request_planner import RequestParam as QueryParam

_CFBD_COMMON_PARAMS: tuple[QueryParam, ...] = (
    QueryParam("year", "year"),
    QueryParam("week", "week"),
    QueryParam("season_type", "seasonType"),
    QueryParam("classification", "classification"),
    QueryParam("team", "team"),
    QueryParam("conference", "conference"),
)
_CFBD_YEAR_TEAM_CONFERENCE: tuple[QueryParam, ...] = (
    QueryParam("year", "year"),
    QueryParam("team", "team"),
    QueryParam("conference", "conference"),
)
_CFBD_YEAR_TEAM_CONFERENCE_SEASON: tuple[QueryParam, ...] = (
    QueryParam("year", "year"),
    QueryParam("team", "team"),
    QueryParam("conference", "conference"),
    QueryParam("season_type", "seasonType"),
)
_CFBD_YEAR_TEAM: tuple[QueryParam, ...] = (
    QueryParam("year", "year"),
    QueryParam("team", "team"),
)
_CFBD_YEAR_TEAM_POSITION: tuple[QueryParam, ...] = _CFBD_YEAR_TEAM + (
    QueryParam("position", "position"),
)
_CFBD_GARBAGE_TIME_PARAM: tuple[QueryParam, ...] = (
    QueryParam("exclude_garbage_time", "excludeGarbageTime"),
)
_CFBD_YEAR_WEEK_SEASON_TEAM_CONFERENCE: tuple[QueryParam, ...] = (
    QueryParam("year", "year"),
    QueryParam("week", "week"),
    QueryParam("season_type", "seasonType"),
    QueryParam("team", "team"),
    QueryParam("conference", "conference"),
)
_CFBD_MEDIA_PARAMS: tuple[QueryParam, ...] = (
    QueryParam("year", "year"),
    QueryParam("week", "week"),
    QueryParam("season_type", "seasonType"),
    QueryParam("team", "team"),
    QueryParam("conference", "conference"),
)

_CFBD_STREAMS: tuple[CollegeSportsStreamSpec, ...] = (
    CollegeSportsStreamSpec(
        "teams",
        "/teams",
        "cfbd_teams",
        (QueryParam("year", "year"), QueryParam("conference", "conference")),
    ),
    CollegeSportsStreamSpec(
        "fbs_teams",
        "/teams/fbs",
        "cfbd_fbs_teams",
        (QueryParam("year", "year"),),
    ),
    CollegeSportsStreamSpec("conferences", "/conferences", "cfbd_conferences"),
    CollegeSportsStreamSpec("venues", "/venues", "cfbd_venues"),
    CollegeSportsStreamSpec(
        "games",
        "/games",
        "cfbd_games",
        _CFBD_COMMON_PARAMS + (QueryParam("game_id", "id"),),
        required_any_config=(("year", "game_id"),),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "game_team_stats",
        "/games/teams",
        "cfbd_game_team_stats",
        _CFBD_COMMON_PARAMS,
        required_config=("year",),
        required_any_config=(("week", "team", "conference"),),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "game_player_stats",
        "/games/players",
        "cfbd_game_player_stats",
        _CFBD_COMMON_PARAMS + (QueryParam("category", "category"),),
        required_config=("year",),
        required_any_config=(("week", "team", "conference"),),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "team_season_stats",
        "/stats/season",
        "cfbd_team_season_stats",
        _CFBD_YEAR_TEAM_CONFERENCE
        + (
            QueryParam("start_week", "startWeek"),
            QueryParam("end_week", "endWeek"),
        ),
        required_any_config=(("year", "team"),),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "player_season_stats",
        "/stats/player/season",
        "cfbd_player_season_stats",
        _CFBD_YEAR_TEAM_CONFERENCE_SEASON
        + (
            QueryParam("start_week", "startWeek"),
            QueryParam("end_week", "endWeek"),
            QueryParam("category", "category"),
        ),
        required_config=("year",),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "advanced_season_stats",
        "/stats/season/advanced",
        "cfbd_advanced_season_stats",
        _CFBD_YEAR_TEAM
        + (
            QueryParam("start_week", "startWeek"),
            QueryParam("end_week", "endWeek"),
        )
        + _CFBD_GARBAGE_TIME_PARAM,
        required_any_config=(("year", "team"),),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "rankings",
        "/rankings",
        "cfbd_rankings",
        (
            QueryParam("year", "year"),
            QueryParam("season_type", "seasonType"),
            QueryParam("week", "week"),
        ),
        required_config=("year",),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "srs_ratings",
        "/ratings/srs",
        "cfbd_srs_ratings",
        _CFBD_YEAR_TEAM_CONFERENCE,
        required_any_config=(("year", "team"),),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "elo_ratings", "/ratings/elo", "cfbd_elo_ratings", _CFBD_YEAR_TEAM_CONFERENCE
    ),
    CollegeSportsStreamSpec(
        "fpi_ratings",
        "/ratings/fpi",
        "cfbd_fpi_ratings",
        _CFBD_YEAR_TEAM_CONFERENCE,
        required_any_config=(("year", "team"),),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "sp_ratings",
        "/ratings/sp",
        "cfbd_sp_ratings",
        _CFBD_YEAR_TEAM,
        required_any_config=(("year", "team"),),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "records",
        "/records",
        "cfbd_records",
        _CFBD_YEAR_TEAM_CONFERENCE,
        required_any_config=(("year", "team"),),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "calendar",
        "/calendar",
        "cfbd_calendar",
        (QueryParam("year", "year"),),
        required_config=("year",),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "lines",
        "/lines",
        "cfbd_lines",
        _CFBD_MEDIA_PARAMS + (QueryParam("game_id", "gameId"),),
        required_any_config=(("year", "game_id"),),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "game_media",
        "/games/media",
        "cfbd_game_media",
        _CFBD_MEDIA_PARAMS,
        required_config=("year",),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "game_weather",
        "/games/weather",
        "cfbd_game_weather",
        _CFBD_MEDIA_PARAMS + (QueryParam("game_id", "gameId"),),
        required_any_config=(("year", "game_id"),),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "coaches",
        "/coaches",
        "cfbd_coaches",
        _CFBD_YEAR_TEAM
        + (
            QueryParam("first_name", "firstName"),
            QueryParam("last_name", "lastName"),
            QueryParam("min_year", "minYear"),
            QueryParam("max_year", "maxYear"),
        ),
    ),
    CollegeSportsStreamSpec(
        "talent",
        "/talent",
        "cfbd_talent",
        (QueryParam("year", "year"),),
        required_config=("year",),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "recruiting_players",
        "/recruiting/players",
        "cfbd_recruiting_players",
        _CFBD_YEAR_TEAM_POSITION
        + (
            QueryParam("state", "state"),
            QueryParam("recruit_classification", "classification"),
        ),
        required_any_config=(("year", "team"),),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "recruiting_teams", "/recruiting/teams", "cfbd_recruiting_teams", _CFBD_YEAR_TEAM
    ),
    CollegeSportsStreamSpec(
        "returning_production",
        "/player/returning",
        "cfbd_returning_production",
        _CFBD_YEAR_TEAM_CONFERENCE,
        required_any_config=(("year", "team"),),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "ppa_teams",
        "/ppa/teams",
        "cfbd_ppa_teams",
        _CFBD_YEAR_TEAM_CONFERENCE + _CFBD_GARBAGE_TIME_PARAM,
        required_any_config=(("year", "team"),),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "ppa_games",
        "/ppa/games",
        "cfbd_ppa_games",
        _CFBD_YEAR_WEEK_SEASON_TEAM_CONFERENCE + _CFBD_GARBAGE_TIME_PARAM,
        required_config=("year",),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "ppa_players_season",
        "/ppa/players/season",
        "cfbd_ppa_players_season",
        _CFBD_YEAR_TEAM_CONFERENCE
        + (
            QueryParam("position", "position"),
            QueryParam("player_id", "playerId"),
            QueryParam("threshold", "threshold"),
        )
        + _CFBD_GARBAGE_TIME_PARAM,
        required_any_config=(("year", "player_id"),),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "ppa_players_games",
        "/ppa/players/games",
        "cfbd_ppa_players_games",
        _CFBD_YEAR_TEAM
        + (
            QueryParam("week", "week"),
            QueryParam("season_type", "seasonType"),
            QueryParam("position", "position"),
            QueryParam("player_id", "playerId"),
            QueryParam("threshold", "threshold"),
        )
        + _CFBD_GARBAGE_TIME_PARAM,
        required_config=("year",),
        required_any_config=(("week", "team"),),
        auto_discover_config=_DISCOVER_YEAR,
    ),
    CollegeSportsStreamSpec(
        "plays",
        "/plays",
        "cfbd_plays",
        _CFBD_COMMON_PARAMS,
        required_config=("year", "week"),
        auto_discover_config=_DISCOVER_YEAR,
    ),
)
