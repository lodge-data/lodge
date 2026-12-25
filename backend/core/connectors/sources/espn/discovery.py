"""Season discovery: every team ESPN files under a season, its roster and its schedule.

A season sync (``seed_mode='season'``) does not start from games. It asks
ESPN's core API for the season's teams (the season team list joined with the
season's group tree, since either can miss a team the other has), then reads
each team's season record, roster and schedule. The schedules, joined, are
the season's games.

A team-season row keeps what is true of the team that season: its names,
colors, logo, home venue and group. The group is the team's conference in
college (``Big Ten Conference``) and its division in the NFL, NBA, NHL and
MLB, read from that season, so a school that changed conference reads the
old one in earlier seasons.

ESPN lists far more college teams than it has rosters for: most teams below
Division I have none. A team with an empty roster is listed in
``without_roster``, not treated as a failure. A roster ESPN lists but cannot
give whole is a ``roster_failures`` entry, which the sync's
``incomplete_games`` policy fails or reports.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Optional

from backend.core.connectors.sources.espn import client
from backend.core.connectors.sources.espn.game import team_table_row
from backend.core.connectors.sources.espn.leagues import League
from backend.core.connectors.sources.espn.rosters import (
    TeamRoster,
    clean_text,
    field_text,
    load_team_roster,
)

TEAM_SEASON_COLUMNS: tuple[str, ...] = (
    "league",
    "season",
    "espn_team_id",
    "display_name",
    "short_name",
    "location",
    "team_name",
    "abbreviation",
    "slug",
    "color",
    "alternate_color",
    "logo_url",
    "is_active",
    "group_id",
    "group_name",
    "group_short_name",
    "group_is_conference",
    "venue_name",
    "venue_city",
    "venue_state",
)
TEAM_SEASON_KEY_COLUMNS: tuple[str, ...] = ("league", "season", "espn_team_id")
#: Teams read at once. Each roster also fetches its athletes several at a time,
#: so this many teams keep a few dozen requests in flight.
_TEAM_WORKERS = 4


@dataclass(frozen=True)
class DiscoveredTeam:
    """One team in one season: its team-season row, its teams-table row, its ESPN URL."""

    season: int
    team_id: str
    url: str
    team_season: dict[str, Any]
    team: dict[str, Any]


@dataclass
class SeasonDiscovery:
    """What ESPN files under one season of a league."""

    season: int
    teams: list[DiscoveredTeam] = field(default_factory=list)
    rosters: list[TeamRoster] = field(default_factory=list)
    without_roster: list[str] = field(default_factory=list)
    roster_failures: list[dict[str, str]] = field(default_factory=list)
    event_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _TeamFound:
    team: DiscoveredTeam
    roster: Optional[TeamRoster]
    roster_problem: Optional[client.EspnRosterUnavailable]
    event_ids: list[str]


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _logo(record: dict[str, Any]) -> Optional[str]:
    for logo in record.get("logos") or []:
        if isinstance(logo, dict) and (href := clean_text(logo.get("href"))):
            return href
    return None


def team_season_row(
    league: League, season: int, team_id: str, record: dict[str, Any],
    group: Optional[dict[str, Any]],
) -> dict[str, Any]:
    """One team-season row from ESPN's season team record and its group record."""

    address = _dict(_dict(record.get("venue")).get("address"))
    group = group or {}
    is_conference = group.get("isConference")
    return {
        "league": league.slug,
        "season": season,
        "espn_team_id": team_id,
        "display_name": clean_text(record.get("displayName")),
        "short_name": clean_text(record.get("shortDisplayName")),
        "location": clean_text(record.get("location")),
        "team_name": clean_text(record.get("name")),
        "abbreviation": clean_text(record.get("abbreviation")),
        "slug": clean_text(record.get("slug")),
        "color": clean_text(record.get("color")),
        "alternate_color": clean_text(record.get("alternateColor")),
        "logo_url": _logo(record),
        "is_active": record.get("isActive") if isinstance(record.get("isActive"), bool) else None,
        "group_id": clean_text(str(group["id"])) if group.get("id") is not None else None,
        "group_name": clean_text(group.get("name")),
        "group_short_name": clean_text(group.get("shortName")),
        "group_is_conference": is_conference if isinstance(is_conference, bool) else None,
        "venue_name": field_text(record, "venue", "fullName"),
        "venue_city": clean_text(address.get("city")),
        "venue_state": clean_text(address.get("state")),
    }


def team_row(league: League, team_id: str, record: dict[str, Any]) -> dict[str, Any]:
    """The teams-table row, the same columns a game's teams give."""

    name = clean_text(record.get("displayName"))
    if name is None:
        raise client.EspnDiscoveryError(f"ESPN {league.path} team {team_id} has no display name")
    return team_table_row(league, team_id, name, record.get("abbreviation"), record.get("color"))


class _Groups:
    """Group records of one season, each fetched once and shared across team threads."""

    def __init__(self, league: League, season: int) -> None:
        self._league, self._season = league, season
        self._lock = threading.Lock()
        self._found: dict[tuple[str, str], dict[str, Any]] = {}

    def of(self, record: dict[str, Any]) -> Optional[dict[str, Any]]:
        link = client.group_link(field_text(record, "groups", "$ref"))
        if link is None:
            return None
        with self._lock:
            if link in self._found:
                return self._found[link]
        group = client.fetch_group(self._league, self._season, *link)
        with self._lock:
            return self._found.setdefault(link, group)


def _find_team(
    league: League, season: int, team_id: str, groups: _Groups, *, rosters: bool, events: bool
) -> _TeamFound:
    url, record = client.fetch_season_team(league, season, team_id)
    team = DiscoveredTeam(
        season=season, team_id=team_id, url=url,
        team_season=team_season_row(league, season, team_id, record, groups.of(record)),
        team=team_row(league, team_id, record),
    )
    roster: Optional[TeamRoster] = None
    problem: Optional[client.EspnRosterUnavailable] = None
    if rosters:
        try:
            roster = load_team_roster(league, season, team_id)
        except client.EspnRosterUnavailable as exc:
            problem = exc
    event_ids = client.fetch_team_event_ids(league, season, team_id) if events else []
    return _TeamFound(team, roster, problem, event_ids)


def discover_season(
    league: League,
    season: int,
    *,
    rosters: bool,
    events: bool,
    raise_if_cancelled: Callable[[], None],
    report: Callable[[int, int], None],
) -> SeasonDiscovery:
    """Every team of ``season`` with, as asked, its roster and its schedule's event ids.

    Blocking: run on a worker thread. Teams come back ordered by ESPN team id
    and event ids in ascending order, so a re-run reads them in the same order.
    """

    team_ids = client.fetch_season_team_ids(league, season)
    groups = _Groups(league, season)
    found = SeasonDiscovery(season=season)
    events_seen: set[str] = set()
    pool = ThreadPoolExecutor(max_workers=_TEAM_WORKERS)
    try:
        futures: list[Future[_TeamFound]] = [
            pool.submit(_find_team, league, season, team_id, groups,
                        rosters=rosters, events=events)
            for team_id in team_ids
        ]
        for done, future in enumerate(futures, start=1):
            raise_if_cancelled()
            result = future.result()
            found.teams.append(result.team)
            if result.roster is not None:
                found.rosters.append(result.roster)
            elif isinstance(result.roster_problem, client.EspnRosterEmpty):
                found.without_roster.append(result.team.team_id)
            elif result.roster_problem is not None:
                found.roster_failures.append({
                    "season": str(season), "team_id": result.team.team_id,
                    "reason": str(result.roster_problem),
                })
            events_seen.update(result.event_ids)
            report(done, len(team_ids))
    except BaseException:
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    pool.shutdown(wait=True)
    found.event_ids = sorted(events_seen, key=int)
    return found


__all__ = [
    "TEAM_SEASON_COLUMNS",
    "TEAM_SEASON_KEY_COLUMNS",
    "DiscoveredTeam",
    "SeasonDiscovery",
    "discover_season",
    "team_row",
    "team_season_row",
]
