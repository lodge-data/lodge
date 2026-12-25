"""CollegeBasketballData.com endpoint catalog."""

from __future__ import annotations

from backend.core.connectors.sources.college_sports_data.contracts import (
    _DISCOVER_SEASON,
    CollegeSportsStreamSpec,
)
from backend.core.connectors.sources.request_planner import RequestParam as QueryParam

_CBBD_COMMON_PARAMS: tuple[QueryParam, ...] = (
    QueryParam("season", "season"),
    QueryParam("season_type", "seasonType"),
    QueryParam("team", "team"),
    QueryParam("conference", "conference"),
    QueryParam("start_date_range", "startDateRange"),
    QueryParam("end_date_range", "endDateRange"),
    QueryParam("tournament", "tournament"),
)
_CBBD_SEASON_TEAM_CONFERENCE: tuple[QueryParam, ...] = (
    QueryParam("season", "season"),
    QueryParam("team", "team"),
    QueryParam("conference", "conference"),
)
_CBBD_STATS_PARAMS: tuple[QueryParam, ...] = (
    QueryParam("season", "season"),
    QueryParam("season_type", "seasonType"),
    QueryParam("team", "team"),
    QueryParam("conference", "conference"),
    QueryParam("start_date_range", "startDateRange"),
    QueryParam("end_date_range", "endDateRange"),
)
_CBBD_LINES_PARAMS: tuple[QueryParam, ...] = (
    QueryParam("season", "season"),
    QueryParam("team", "team"),
    QueryParam("conference", "conference"),
    QueryParam("start_date_range", "startDateRange"),
    QueryParam("end_date_range", "endDateRange"),
)
_CBBD_YEAR_TEAM_CONFERENCE: tuple[QueryParam, ...] = (
    QueryParam("year", "year"),
    QueryParam("team", "team"),
    QueryParam("conference", "conference"),
)
_CBBD_RATINGS_PARAMS: tuple[QueryParam, ...] = _CBBD_SEASON_TEAM_CONFERENCE

_CBBD_STREAMS: tuple[CollegeSportsStreamSpec, ...] = (
    CollegeSportsStreamSpec(
        "teams",
        "/teams",
        "cbbd_teams",
        (QueryParam("season", "season"), QueryParam("conference", "conference")),
    ),
    CollegeSportsStreamSpec("conferences", "/conferences", "cbbd_conferences"),
    CollegeSportsStreamSpec(
        "conference_history", "/conferences/history", "cbbd_conference_history"
    ),
    CollegeSportsStreamSpec("venues", "/venues", "cbbd_venues"),
    CollegeSportsStreamSpec(
        "games",
        "/games",
        "cbbd_games",
        _CBBD_COMMON_PARAMS + (QueryParam("status", "status"),),
    ),
    CollegeSportsStreamSpec(
        "game_team_stats", "/games/teams", "cbbd_game_team_stats", _CBBD_COMMON_PARAMS
    ),
    CollegeSportsStreamSpec(
        "game_player_stats", "/games/players", "cbbd_game_player_stats", _CBBD_COMMON_PARAMS
    ),
    CollegeSportsStreamSpec("game_media", "/games/media", "cbbd_game_media", _CBBD_COMMON_PARAMS),
    CollegeSportsStreamSpec(
        "team_season_stats",
        "/stats/team/season",
        "cbbd_team_season_stats",
        _CBBD_STATS_PARAMS,
        required_any_config=(("season", "team"),),
        auto_discover_config=_DISCOVER_SEASON,
    ),
    CollegeSportsStreamSpec(
        "team_shooting_stats",
        "/stats/team/shooting/season",
        "cbbd_team_shooting_stats",
        _CBBD_STATS_PARAMS,
        required_config=("season",),
        required_any_config=(("conference", "team"),),
        auto_discover_config=_DISCOVER_SEASON,
    ),
    CollegeSportsStreamSpec(
        "player_season_stats",
        "/stats/player/season",
        "cbbd_player_season_stats",
        _CBBD_STATS_PARAMS,
        required_config=("season",),
        auto_discover_config=_DISCOVER_SEASON,
    ),
    CollegeSportsStreamSpec(
        "player_shooting_stats",
        "/stats/player/shooting/season",
        "cbbd_player_shooting_stats",
        _CBBD_STATS_PARAMS,
        required_config=("season",),
        required_any_config=(("conference", "team"),),
        auto_discover_config=_DISCOVER_SEASON,
    ),
    CollegeSportsStreamSpec(
        "team_leaderboard_stats",
        "/stats/team/leaderboard",
        "cbbd_team_leaderboard_stats",
        _CBBD_SEASON_TEAM_CONFERENCE,
    ),
    CollegeSportsStreamSpec(
        "rankings",
        "/rankings",
        "cbbd_rankings",
        _CBBD_RATINGS_PARAMS
        + (
            QueryParam("season_type", "seasonType"),
            QueryParam("week", "week"),
            QueryParam("poll_type", "pollType"),
        ),
    ),
    CollegeSportsStreamSpec(
        "srs_ratings", "/ratings/srs", "cbbd_srs_ratings", _CBBD_RATINGS_PARAMS
    ),
    CollegeSportsStreamSpec(
        "adjusted_ratings", "/ratings/adjusted", "cbbd_adjusted_ratings", _CBBD_RATINGS_PARAMS
    ),
    CollegeSportsStreamSpec(
        "elo_ratings", "/ratings/elo", "cbbd_elo_ratings", _CBBD_RATINGS_PARAMS
    ),
    CollegeSportsStreamSpec("lines", "/lines", "cbbd_lines", _CBBD_LINES_PARAMS),
    CollegeSportsStreamSpec("line_providers", "/lines/providers", "cbbd_line_providers"),
    CollegeSportsStreamSpec(
        "scoreboard", "/scoreboard", "cbbd_scoreboard", (QueryParam("conference", "conference"),)
    ),
    CollegeSportsStreamSpec(
        "recruiting_players",
        "/recruiting/players",
        "cbbd_recruiting_players",
        _CBBD_YEAR_TEAM_CONFERENCE + (QueryParam("position", "position"),),
    ),
    CollegeSportsStreamSpec(
        "recruiting_teams",
        "/recruiting/teams",
        "cbbd_recruiting_teams",
        _CBBD_YEAR_TEAM_CONFERENCE,
    ),
    CollegeSportsStreamSpec(
        "recruiting_portal",
        "/recruiting/portal",
        "cbbd_recruiting_portal",
        (
            QueryParam("year", "year"),
            QueryParam("source_team", "sourceTeam"),
            QueryParam("destination_team", "destinationTeam"),
            QueryParam("source_conference", "sourceConference"),
            QueryParam("destination_conference", "destinationConference"),
            QueryParam("position", "position"),
        ),
    ),
    CollegeSportsStreamSpec("play_types", "/plays/types", "cbbd_play_types"),
    CollegeSportsStreamSpec("draft_teams", "/draft/teams", "cbbd_draft_teams"),
    CollegeSportsStreamSpec("draft_positions", "/draft/positions", "cbbd_draft_positions"),
    CollegeSportsStreamSpec(
        "draft_picks",
        "/draft/picks",
        "cbbd_draft_picks",
        (
            QueryParam("year", "year"),
            QueryParam("draft_team", "draftTeam"),
            QueryParam("source_team", "sourceTeam"),
            QueryParam("position", "position"),
        ),
    ),
    CollegeSportsStreamSpec(
        "team_roster",
        "/teams/roster",
        "cbbd_team_roster",
        (QueryParam("season", "season"), QueryParam("team", "team")),
        required_config=("season",),
        auto_discover_config=_DISCOVER_SEASON,
    ),
    CollegeSportsStreamSpec(
        "team_plays",
        "/plays/team",
        "cbbd_team_plays",
        (
            QueryParam("season", "season"),
            QueryParam("team", "team"),
            QueryParam("shooting_plays_only", "shootingPlaysOnly"),
        ),
        required_config=("season", "team"),
        auto_discover_config=_DISCOVER_SEASON,
    ),
    CollegeSportsStreamSpec(
        "team_lineups",
        "/lineups/team",
        "cbbd_team_lineups",
        (
            QueryParam("season", "season"),
            QueryParam("team", "team"),
            QueryParam("start_date_range", "startDateRange"),
            QueryParam("end_date_range", "endDateRange"),
        ),
        required_config=("season", "team"),
        auto_discover_config=_DISCOVER_SEASON,
    ),
)
