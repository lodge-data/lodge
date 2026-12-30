"""The ESPN connector's settings, checked once when the source is built.

Games are named one of three ways (``seed_mode``):

* ``list``: ESPN event ids in the config.
* ``datatable``: a column of event ids in a project table, which a pipeline
  can bind to an upstream table.
* ``dates``: every game ESPN's scoreboard files from ``start_date`` to
  ``end_date`` (inclusive, ESPN's US Eastern calendar days). Games on those
  days that are not final (scheduled, postponed, canceled) are reported in
  the sync result, not loaded.
* ``season``: everything ESPN files under each of ``seasons`` (season years,
  or ``"current"``): every team, every roster and every game on any team's
  schedule (:mod:`.discovery`). ``load_games`` set to false reads the teams
  and rosters alone.

The plays and games tables are written whenever games are loaded (plays can
be turned off, and must be for soccer). Teams, team seasons, player stats,
win probability and rosters are written when they are given a table name.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable, Optional

from backend.core.connectors.sources.config_coerce import coerce_uuid
from backend.core.connectors.sources.espn.game import normalize_event_id
from backend.core.connectors.sources.espn.leagues import (
    DEFAULT_LEAGUE,
    League,
    parse_league,
    parse_scoreboard_group,
)
from backend.core.connectors.sources.espn.sport_plays import SPORT_PLAYS

DEFAULT_PLAYS_TABLE_NAME = "espn_plays"
DEFAULT_GAMES_TABLE_NAME = "espn_games"
SEED_MODES = ("list", "datatable", "dates", "season")
CURRENT_SEASON = "current"
#: A full college basketball season is about 900 teams, 14,500 athletes and
#: 6,200 games: some 4 minutes to discover and 15 to 25 to load its games. This
#: many seasons fit well inside a sync's 4 hours.
MAX_SEASONS_PER_SYNC = 5
_SEASON_YEARS = range(1900, 2201)
INCOMPLETE_GAME_POLICIES = ("fail", "skip")
# Holding a sync's rows in memory bounds it: about a month of a full college
# basketball slate, or a season of an NFL or NHL team's games. A list or table
# naming more is refused; a date range holding more is written in batches, as a
# season is.
MAX_EVENTS_PER_SYNC = 1000
MAX_DATE_SPAN_DAYS = 366


class EspnConfigError(ValueError):
    """A ``config`` value, or a seed table, this connector cannot act on."""


@dataclass(frozen=True)
class EspnConfig:
    league: League
    seed_mode: str
    listed_ids: tuple[str, ...]
    seed_datatable_id: Optional[uuid.UUID]
    seed_column: Optional[str]
    start_date: Optional[date]
    end_date: Optional[date]
    seasons: tuple[int | str, ...]
    load_games: bool
    scoreboard_group: Optional[str]
    include_plays: bool
    incomplete_games: str
    video_id: Optional[str]
    plays_table_name: str
    games_table_name: str
    teams_table_name: Optional[str]
    player_stats_table_name: Optional[str]
    win_probability_table_name: Optional[str]
    rosters_table_name: Optional[str]
    team_seasons_table_name: Optional[str]


def event_ids(values: Iterable[Any], *, where: str) -> list[str]:
    """Distinct event ids in first-seen order; malformed ids are an error.

    Stops at the first id past the per-sync limit, so an oversized seed is
    refused without being read to the end.
    """

    ids: dict[str, None] = {}
    for value in values:
        try:
            event_id = normalize_event_id(value)
        except ValueError as exc:
            raise EspnConfigError(f"{where}: {exc}") from None
        if event_id is None or event_id in ids:
            continue
        ids[event_id] = None
        if len(ids) > MAX_EVENTS_PER_SYNC:
            raise EspnConfigError(
                f"{where} names more than {MAX_EVENTS_PER_SYNC} games, the most one sync loads. "
                "seed_mode 'dates' and 'season' have no such limit"
            )
    return list(ids)


def _date(config: dict[str, Any], key: str) -> date:
    raw = config.get(key)
    try:
        return date.fromisoformat(str(raw).strip())
    except ValueError:
        raise EspnConfigError(f"{key} must be a date like 2026-11-03, not {raw!r}") from None


def _optional_name(config: dict[str, Any], key: str) -> Optional[str]:
    value = config.get(key)
    if value in (None, ""):
        return None
    if not isinstance(value, str) or not value.strip():
        raise EspnConfigError(f"{key} must be a non-empty string")
    return value.strip()


def _name(config: dict[str, Any], key: str, default: str) -> str:
    return _optional_name(config, key) or default


def table_names(config: dict[str, Any]) -> list[str]:
    """The tables a sync with ``config`` writes."""

    names = []
    if config.get("load_games", True) is not False:
        if config.get("include_plays", True) is not False:
            names.append(_name(config, "output_table_name", DEFAULT_PLAYS_TABLE_NAME))
        names.append(_name(config, "games_table_name", DEFAULT_GAMES_TABLE_NAME))
    for key in (
        "teams_table_name", "player_stats_table_name", "win_probability_table_name",
        "rosters_table_name", "team_seasons_table_name",
    ):
        if name := _optional_name(config, key):
            names.append(name)
    return names


def _video_id(raw: Any, listed_ids: list[str], seed_mode: str) -> Optional[str]:
    if raw is None or raw == "":
        return None
    try:
        video_id = str(uuid.UUID(str(raw)))
    except ValueError:
        raise EspnConfigError("video_id must be a video id") from None
    # A video is one game's; with several games there is no telling which.
    if seed_mode != "list" or len(listed_ids) != 1:
        raise EspnConfigError("video_id needs exactly one game in seed_items")
    return video_id


def _seasons(raw: Any) -> tuple[int | str, ...]:
    if not isinstance(raw, list) or not raw:
        raise EspnConfigError(
            "seasons must list at least one season year, for example [2024], or 'current'"
        )
    seasons: dict[int | str, None] = {}
    for value in raw:
        if isinstance(value, str) and value.strip().lower() == CURRENT_SEASON:
            seasons[CURRENT_SEASON] = None
            continue
        text = value.strip() if isinstance(value, str) else value
        if isinstance(text, bool) or not (isinstance(text, int) or (
                isinstance(text, str) and text.isdigit())) or int(text) not in _SEASON_YEARS:
            raise EspnConfigError(
                f"{value!r} is not a season. Give ESPN's season year (2024 is 2023-24 "
                "college basketball) or 'current'"
            )
        seasons[int(text)] = None
    if len(seasons) > MAX_SEASONS_PER_SYNC:
        raise EspnConfigError(
            f"seasons names {len(seasons)} seasons, more than the {MAX_SEASONS_PER_SYNC} "
            "one sync reads. Split them across connectors or syncs"
        )
    return tuple(seasons)


def parse_config(config: dict[str, Any]) -> EspnConfig:
    try:
        league = parse_league(config.get("league") or DEFAULT_LEAGUE)
        group = parse_scoreboard_group(config.get("scoreboard_group"))
    except ValueError as exc:
        raise EspnConfigError(str(exc)) from None
    seed_mode = config.get("seed_mode") or "list"
    if seed_mode not in SEED_MODES:
        raise EspnConfigError(f"seed_mode must be one of {', '.join(SEED_MODES)}")
    listed: list[str] = []
    datatable_id: Optional[uuid.UUID] = None
    column: Optional[str] = None
    start = end = None
    seasons: tuple[int | str, ...] = ()
    if seed_mode == "list":
        raw = config.get("seed_items")
        if not isinstance(raw, list):
            raise EspnConfigError("seed_items must be a list of ESPN event ids")
        listed = event_ids(raw, where="seed_items")
        if not listed:
            raise EspnConfigError("seed_items must name at least one event id")
    elif seed_mode == "datatable":
        datatable_id = coerce_uuid(
            config.get("seed_datatable_id"), field="seed_datatable_id",
            error_class=EspnConfigError,
        )
        raw_column = config.get("seed_column")
        if not isinstance(raw_column, str) or not raw_column.strip():
            raise EspnConfigError("seed_column must name the column holding ESPN event ids")
        column = raw_column.strip()
    elif seed_mode == "season":
        seasons = _seasons(config.get("seasons"))
    else:
        start, end = _date(config, "start_date"), _date(config, "end_date")
        if end < start:
            raise EspnConfigError("end_date must not be before start_date")
        if (end - start).days + 1 > MAX_DATE_SPAN_DAYS:
            raise EspnConfigError(
                f"the date range spans more than {MAX_DATE_SPAN_DAYS} days. "
                "Split it into shorter ranges"
            )
    load_games = config.get("load_games", True)
    if not isinstance(load_games, bool):
        raise EspnConfigError("load_games must be true or false")
    if not load_games and seed_mode != "season":
        raise EspnConfigError("load_games can be false only with seed_mode 'season'")
    include_plays = config.get("include_plays", True)
    if not isinstance(include_plays, bool):
        raise EspnConfigError("include_plays must be true or false")
    include_plays = include_plays and load_games
    if include_plays and league.sport not in SPORT_PLAYS:
        raise EspnConfigError(
            f"ESPN publishes no play-by-play for {league.sport}. Set include_plays to false"
        )
    # A season always holds games ESPN never finished filing (about 3% of a
    # college basketball season has no complete play-by-play), so a season
    # sync lists them by default rather than failing on them.
    incomplete = config.get("incomplete_games") or ("skip" if seed_mode == "season" else "fail")
    if incomplete not in INCOMPLETE_GAME_POLICIES:
        raise EspnConfigError("incomplete_games must be 'fail' or 'skip'")
    names = table_names({**config, "include_plays": include_plays, "load_games": load_games})
    if len(names) != len(set(names)):
        raise EspnConfigError("output table names must be distinct")
    if not names:
        raise EspnConfigError(
            "with load_games false, name a teams, team seasons or rosters table to write"
        )
    team_seasons = _optional_name(config, "team_seasons_table_name")
    if team_seasons and seed_mode != "season":
        raise EspnConfigError("team_seasons_table_name needs seed_mode 'season'")
    if not load_games and (_optional_name(config, "player_stats_table_name")
                           or _optional_name(config, "win_probability_table_name")):
        raise EspnConfigError(
            "player stats and win probability come from games. Set load_games to true"
        )
    return EspnConfig(
        league=league,
        seed_mode=seed_mode,
        listed_ids=tuple(listed),
        seed_datatable_id=datatable_id,
        seed_column=column,
        start_date=start,
        end_date=end,
        seasons=seasons,
        load_games=load_games,
        scoreboard_group=group or league.default_scoreboard_group(),
        include_plays=include_plays,
        incomplete_games=incomplete,
        video_id=_video_id(config.get("video_id"), listed, seed_mode),
        plays_table_name=_name(config, "output_table_name", DEFAULT_PLAYS_TABLE_NAME),
        games_table_name=_name(config, "games_table_name", DEFAULT_GAMES_TABLE_NAME),
        teams_table_name=_optional_name(config, "teams_table_name"),
        player_stats_table_name=_optional_name(config, "player_stats_table_name"),
        win_probability_table_name=_optional_name(config, "win_probability_table_name"),
        rosters_table_name=_optional_name(config, "rosters_table_name"),
        team_seasons_table_name=team_seasons,
    )


__all__ = [
    "CURRENT_SEASON",
    "DEFAULT_GAMES_TABLE_NAME",
    "DEFAULT_PLAYS_TABLE_NAME",
    "MAX_DATE_SPAN_DAYS",
    "MAX_EVENTS_PER_SYNC",
    "MAX_SEASONS_PER_SYNC",
    "EspnConfig",
    "EspnConfigError",
    "event_ids",
    "parse_config",
    "table_names",
]
