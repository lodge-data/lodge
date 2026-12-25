"""One ESPN game summary: its identity checks, its game row, and its teams.

Every id (game, team, athlete, play) stays text: ESPN ids are identifiers,
not quantities, and an absent id must read as empty rather than turn a whole
column into floats.

A game becomes rows only when ESPN calls it final and the summary is for the
league that was asked for. Anything else raises :class:`EspnGameError` naming
the event and the reason, so a sync never commits a silently empty or
half-filled game.

The game row names the teams, the final score, the venue when ESPN gives
one, the UTC start time, the game's US Eastern calendar date (the date ESPN
files it under on the scoreboard, so a 9 PM Pacific start keeps its day), and
the project video of the game when the caller knows it.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Optional
from zoneinfo import ZoneInfo

from backend.core.connectors.sources.espn.leagues import League

#: The games table columns, in order: one row per final game.
GAME_COLUMNS: tuple[str, ...] = (
    "espn_event_id",
    "game_name",
    "game_date",
    "start_time",
    "sport",
    "league",
    "season",
    "season_type",
    "venue",
    "home_team_id",
    "home_team",
    "away_team_id",
    "away_team",
    "home_score",
    "away_score",
    "video_id",
)
GAME_KEY_COLUMNS: tuple[str, ...] = ("espn_event_id",)
TEAM_KEY_COLUMNS: tuple[str, ...] = ("league", "espn_team_id")
GAME_DATE_ZONE = ZoneInfo("America/New_York")
#: ESPN's season types shared by the US leagues. Soccer files a league-specific
#: type per competition season, which names no phase and is left empty.
SEASON_TYPES = {1: "preseason", 2: "regular", 3: "postseason", 4: "offseason"}

_EVENT_ID = re.compile(r"[0-9]{1,20}")
# "12:34", "0:45.2", or seconds alone ("45.2") inside the last minute.
_CLOCK = re.compile(r"(?:(\d{1,2}):)?(\d{1,2}(?:\.\d+)?)")


class EspnGameError(ValueError):
    """An event that cannot become complete rows."""

    def __init__(self, event_id: str, reason: str) -> None:
        super().__init__(f"ESPN event {event_id}: {reason}")
        self.event_id = event_id
        self.reason = reason


def normalize_event_id(value: Any) -> Optional[str]:
    """An ESPN event id as text, ``None`` for a blank cell.

    Accepts the integers and integral floats a hand-loaded table may hold.
    Raises ``ValueError`` for anything that is not a plain run of digits, so
    a malformed id is reported rather than skipped and can never reach the
    request URL.
    """

    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{value!r} is not an ESPN event id")
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, float):
        if value != value:  # NaN: an empty cell in a float column
            return None
        if not value.is_integer():
            raise ValueError(f"{value!r} is not an ESPN event id")
        text = str(int(value))
    else:
        text = str(value).strip()
        if not text:
            return None
    if not _EVENT_ID.fullmatch(text):
        raise ValueError(f"{text!r} is not an ESPN event id (digits only)")
    return text


def clock_seconds(display: str) -> float:
    """Seconds on ESPN's game clock display."""

    match = _CLOCK.fullmatch(display.strip())
    if match is None:
        raise ValueError(f"unrecognized game clock {display!r}")
    minutes = int(match.group(1) or 0)
    return minutes * 60 + float(match.group(2))


def whole_number(event_id: str, what: str, value: Any) -> int:
    if isinstance(value, bool):
        raise EspnGameError(event_id, f"{what} is not a whole number ({value!r})")
    try:
        return int(value)
    except (TypeError, ValueError):
        raise EspnGameError(event_id, f"{what} is not a whole number ({value!r})") from None


def check_league(event_id: str, payload: dict[str, Any], league: League) -> None:
    slug = ((payload.get("header") or {}).get("league") or {}).get("slug")
    if slug != league.slug:
        raise EspnGameError(
            event_id, f"the summary is for league {slug!r}, not the requested {league.slug!r}"
        )


def _competition(event_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    competitions = (payload.get("header") or {}).get("competitions") or []
    if not competitions or not isinstance(competitions[0], dict):
        raise EspnGameError(event_id, "the summary has no competition header")
    return competitions[0]


class EspnGamesUnavailable(RuntimeError):
    """One or more configured games cannot become complete rows."""

    def __init__(self, failures: list[EspnGameError], *, written: str = "nothing was written"):
        detail = "; ".join(str(failure) for failure in failures)
        super().__init__(f"{len(failures)} game(s) could not be loaded, {written}: {detail}")
        self.failures = failures


def not_final_status(event_id: str, payload: dict[str, Any]) -> Optional[str]:
    """ESPN's status of a game that is not final (scheduled, postponed); ``None`` once final."""

    status = ((_competition(event_id, payload).get("status") or {}).get("type")) or {}
    if status.get("completed") is True:
        return None
    return str(status.get("detail") or status.get("description") or "unknown status")


def final_sides(event_id: str, payload: dict[str, Any], league: League) -> dict[str, dict]:
    """The home and away sides of a final game in ``league``: id, name, final score."""

    check_league(event_id, payload, league)
    competition = _competition(event_id, payload)
    if (detail := not_final_status(event_id, payload)) is not None:
        raise EspnGameError(event_id, f"the game is not final ({detail})")
    sides: dict[str, dict[str, Any]] = {}
    for competitor in competition.get("competitors") or []:
        side = competitor.get("homeAway") if isinstance(competitor, dict) else None
        team = competitor.get("team") if isinstance(competitor, dict) else None
        if side in ("home", "away") and isinstance(team, dict) and competitor.get("id"):
            sides[side] = {
                "id": str(competitor["id"]),
                "name": team.get("displayName"),
                "score": whole_number(event_id, f"the final {side} score", competitor.get("score")),
            }
    if set(sides) != {"home", "away"}:
        raise EspnGameError(event_id, "the summary does not name both a home and an away team")
    if sides["home"]["id"] == sides["away"]["id"]:
        raise EspnGameError(event_id, "the summary names the same team on both sides")
    return sides


def _start_time(event_id: str, payload: dict[str, Any]) -> datetime:
    raw = _competition(event_id, payload).get("date")
    if not isinstance(raw, str) or not raw.strip():
        raise EspnGameError(event_id, "the summary has no start time")
    try:
        start = datetime.fromisoformat(raw.strip())
    except ValueError:
        raise EspnGameError(event_id, f"the start time {raw!r} is not a timestamp") from None
    if start.tzinfo is None:
        raise EspnGameError(event_id, f"the start time {raw!r} has no time zone")
    return start


def game_row(
    event_id: str, payload: dict[str, Any], league: League, *, video_id: Optional[str] = None
) -> dict[str, Any]:
    """One row for a final game: who played, where, when, and the score.

    ``video_id`` is the project video of this game, when the caller knows it;
    ESPN does not, so it is otherwise empty.
    """

    sides = final_sides(event_id, payload, league)
    home, away = sides["home"], sides["away"]
    start = _start_time(event_id, payload)
    venue = ((payload.get("gameInfo") or {}).get("venue") or {}).get("fullName")
    season = (payload.get("header") or {}).get("season") or {}
    year, kind = season.get("year"), season.get("type")
    return {
        "espn_event_id": event_id,
        "game_name": f"{away['name']} at {home['name']}",
        "game_date": start.astimezone(GAME_DATE_ZONE).date().isoformat(),
        "start_time": start.isoformat(),
        "sport": league.sport,
        "league": league.slug,
        "season": year if isinstance(year, int) and not isinstance(year, bool) else None,
        "season_type": SEASON_TYPES.get(kind) if isinstance(kind, int) else None,
        "venue": venue if isinstance(venue, str) and venue.strip() else None,
        "home_team_id": home["id"],
        "home_team": home["name"],
        "away_team_id": away["id"],
        "away_team": away["name"],
        "home_score": home["score"],
        "away_score": away["score"],
        "video_id": video_id,
    }


def team_table_row(
    league: League, team_id: str, name: str, abbreviation: Any, color: Any
) -> dict[str, Any]:
    """A teams-table row, whether the team came from a game or a season's team list."""

    def text(value: Any) -> Optional[str]:
        return value.strip() or None if isinstance(value, str) else None

    return {
        "league": league.slug,
        "espn_team_id": team_id,
        "name": name.strip(),
        "abbreviation": text(abbreviation),
        "color": text(color),
    }


def team_rows(event_id: str, payload: dict[str, Any], league: League) -> list[dict[str, Any]]:
    """The two teams of a final game, keyed by ``(league, espn_team_id)``."""

    final_sides(event_id, payload, league)
    rows = []
    for competitor in _competition(event_id, payload).get("competitors") or []:
        if not isinstance(competitor, dict) or competitor.get("homeAway") not in {"home", "away"}:
            continue
        team = competitor.get("team") or {}
        team_id, name = competitor.get("id"), team.get("displayName")
        if not team_id or not isinstance(name, str) or not name.strip():
            raise EspnGameError(event_id, "a team has no id or display name")
        if any(team.get(field) is not None and not isinstance(team[field], str)
               for field in ("abbreviation", "color")):
            raise EspnGameError(event_id, "a team has invalid abbreviation or color")
        rows.append(team_table_row(league, str(team_id), name, team.get("abbreviation"),
                                   team.get("color")))
    return rows


__all__ = [
    "GAME_COLUMNS",
    "GAME_KEY_COLUMNS",
    "TEAM_KEY_COLUMNS",
    "EspnGameError",
    "EspnGamesUnavailable",
    "check_league",
    "clock_seconds",
    "final_sides",
    "game_row",
    "normalize_event_id",
    "not_final_status",
    "team_rows",
    "team_table_row",
    "whole_number",
]
