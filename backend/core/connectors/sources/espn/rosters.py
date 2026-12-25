"""Season rosters of the teams in loaded games.

A roster row is one athlete on one team in one season, keyed by
``(league, season, espn_team_id, athlete_id)``. The season is the game's own
(``header.season.year``, ESPN's season year, e.g. 2024 for 2023-24 college
basketball). Which athletes a team had that season is historical: ESPN's core
API lists the season's roster, not today's. ``athlete_id`` is the id the box
score and play text use.

ESPN's athlete record does not change with the season, though: asked for any
season, it gives the athlete's jersey, position, class, height, weight and
headshot as they are today (a 2023-24 freshman reads "Senior" in 2026-27).
Those columns are named ``current_*`` and ``current_as_of`` is the date they
were read. Name, birthplace, date of birth and handedness do not change.
ESPN's ``age`` and ``status`` are left out.

Each team's roster is fetched once per sync and shared by every game it
plays. A roster ESPN does not have fails each game that needs it with an
:class:`EspnGameError`, so ``incomplete_games`` decides, as for any missing
table, whether the sync fails or skips those games.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Optional

from backend.core.connectors.sources.espn import client
from backend.core.connectors.sources.espn.game import EspnGameError, final_sides
from backend.core.connectors.sources.espn.leagues import League

ROSTER_COLUMNS: tuple[str, ...] = (
    "league",
    "season",
    "espn_team_id",
    "athlete_id",
    "athlete_name",
    "first_name",
    "last_name",
    "current_jersey",
    "current_position",
    "current_position_name",
    "current_class_year",
    "current_experience_years",
    "current_height_inches",
    "current_weight_pounds",
    "current_display_height",
    "current_display_weight",
    "current_headshot_url",
    "current_as_of",
    "birth_city",
    "birth_state",
    "birth_country",
    "date_of_birth",
    "bats",
    "throws",
    "shoots",
)
ROSTER_KEY_COLUMNS: tuple[str, ...] = ("league", "season", "espn_team_id", "athlete_id")
_SEASONS = range(1900, 2201)


@dataclass(frozen=True)
class TeamRoster:
    """One team's athletes in one season, with the ESPN URL they were listed at."""

    league: str
    season: int
    team_id: str
    url: str
    rows: tuple[dict[str, Any], ...]


def game_season(event_id: str, payload: dict[str, Any]) -> int:
    """ESPN's season year for a game, from its summary header."""

    year = ((payload.get("header") or {}).get("season") or {}).get("year")
    if isinstance(year, bool) or not isinstance(year, int) or year not in _SEASONS:
        raise EspnGameError(event_id, f"the summary names no season year ({year!r})")
    return year


def clean_text(value: Any) -> Optional[str]:
    """``value`` stripped, or ``None`` when it is not text or is blank."""

    return value.strip() or None if isinstance(value, str) else None


def field_text(record: dict[str, Any], key: str, inner: str) -> Optional[str]:
    """``record[key][inner]`` as :func:`clean_text`, ``None`` when either is missing."""

    value = record.get(key)
    return clean_text(value.get(inner)) if isinstance(value, dict) else None


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return float(value)


def _whole(value: Any) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def roster_rows(
    league: League, season: int, team_id: str, athletes: list[dict[str, Any]], as_of: date
) -> tuple[dict[str, Any], ...]:
    """One row per athlete record ``client.fetch_roster`` returned on ``as_of``."""

    rows = []
    for record in athletes:
        raw_experience = record.get("experience")
        experience: dict[str, Any] = raw_experience if isinstance(raw_experience, dict) else {}
        born = clean_text(record.get("dateOfBirth"))
        rows.append({
            "league": league.slug,
            "season": season,
            "espn_team_id": team_id,
            "athlete_id": str(record["id"]),
            "athlete_name": clean_text(record.get("displayName")),
            "first_name": clean_text(record.get("firstName")),
            "last_name": clean_text(record.get("lastName")),
            "current_jersey": clean_text(record.get("jersey")),
            "current_position": field_text(record, "position", "abbreviation"),
            "current_position_name": field_text(record, "position", "displayName"),
            # College only: Freshman, Sophomore, Junior, Senior, Graduate.
            "current_class_year": clean_text(experience.get("displayValue")),
            "current_experience_years": _whole(experience.get("years")),
            "current_height_inches": _number(record.get("height")),
            "current_weight_pounds": _number(record.get("weight")),
            "current_display_height": clean_text(record.get("displayHeight")),
            "current_display_weight": clean_text(record.get("displayWeight")),
            "current_headshot_url": field_text(record, "headshot", "href"),
            "current_as_of": as_of.isoformat(),
            "birth_city": field_text(record, "birthPlace", "city"),
            "birth_state": field_text(record, "birthPlace", "state"),
            "birth_country": field_text(record, "birthPlace", "country"),
            "date_of_birth": born[:10] if born else None,
            "bats": field_text(record, "bats", "abbreviation"),
            "throws": field_text(record, "throws", "abbreviation"),
            "shoots": field_text(record, "hand", "abbreviation"),
        })
    return tuple(rows)


def load_team_roster(league: League, season: int, team_id: str) -> TeamRoster:
    """One team's season roster, read now; raises what ``client.fetch_roster`` raises."""

    url, athletes = client.fetch_roster(league, season, team_id)
    today = datetime.now(UTC).date()
    return TeamRoster(league.slug, season, team_id, url,
                      roster_rows(league, season, team_id, athletes, today))


class RosterCache:
    """Each team's season roster, fetched at most once per sync."""

    def __init__(self, league: League) -> None:
        self._league = league
        # A roster ESPN cannot give is remembered too, so it is asked once.
        self._found: dict[tuple[int, str], TeamRoster | Exception] = {}

    def for_game(self, event_id: str, payload: dict[str, Any]) -> list[TeamRoster]:
        """Both teams' rosters for the game's season; :class:`EspnGameError` if one is missing."""

        sides = final_sides(event_id, payload, self._league)
        season = game_season(event_id, payload)
        rosters = []
        for side in ("home", "away"):
            found = self._roster(season, sides[side]["id"])
            if isinstance(found, Exception):
                raise EspnGameError(event_id, str(found))
            rosters.append(found)
        return rosters

    def _roster(self, season: int, team_id: str) -> TeamRoster | Exception:
        key = (season, team_id)
        if key not in self._found:
            try:
                self._found[key] = load_team_roster(self._league, season, team_id)
            except (client.EspnRosterUnavailable, ValueError) as exc:
                self._found[key] = exc
        return self._found[key]


__all__ = [
    "ROSTER_COLUMNS",
    "clean_text",
    "field_text",
    "clean_text",
    "field_text",
    "ROSTER_KEY_COLUMNS",
    "RosterCache",
    "TeamRoster",
    "game_season",
    "load_team_roster",
    "roster_rows",
]
