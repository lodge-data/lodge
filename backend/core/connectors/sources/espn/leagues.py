"""ESPN leagues: ``sport/league`` paths, and the URLs built from them.

ESPN's public site API serves every sport under one path shape,
``/apis/site/v2/sports/{sport}/{league}/...``, so a league is named by that
pair, for example ``basketball/mens-college-basketball``, ``football/nfl`` or
``soccer/eng.1``. The sport decides how a game's play-by-play is read
(:mod:`.sport_plays`); everything else (scoreboard, summary header, box
score, win probability) has the same shape in every sport.

College scoreboards list only ranked games unless they are asked for a
division, so the college leagues carry their Division I (basketball) or
FBS (football) group as the default ``groups=`` value.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Final, Optional
from urllib.parse import urlencode

ESPN_HOST: Final = "site.api.espn.com"
#: ESPN's core API, the only source of a past season's roster: the site API
#: answers a past season with just the players still on the team.
ESPN_CORE_HOST: Final = "sports.core.api.espn.com"
#: Sports this connector can read. A league of any of them works: the
#: league slug is not a closed list, ESPN answers or names it unknown.
SPORTS: Final = ("basketball", "football", "baseball", "hockey", "soccer")
DEFAULT_LEAGUE: Final = "basketball/mens-college-basketball"
#: Scoreboard ``groups=`` that lists every game of the division, not just ranked ones.
DEFAULT_SCOREBOARD_GROUPS: Final = {
    "basketball/mens-college-basketball": "50",
    "basketball/womens-college-basketball": "50",
    "football/college-football": "80",
}
#: The most games one scoreboard request is asked for; a day listing this many
#: is refused rather than read in part.
SCOREBOARD_LIMIT: Final = 1000
#: The page size asked of a season roster, above any team's count.
ROSTER_LIMIT: Final = 1000
#: The page size asked of core API listings (a season's teams, a team's
#: schedule). ESPN caps a page at 1000; longer listings are read page by page.
CORE_PAGE_LIMIT: Final = 1000
#: ESPN's regular season type, whose group tree lists every team of a season.
REGULAR_SEASON_TYPE: Final = 2

_SLUG = re.compile(r"[a-z0-9][a-z0-9.\-]{0,63}")
_GROUP = re.compile(r"[0-9]{1,6}")
#: The league setting's shape, for the connector form. :func:`parse_league` is the check.
LEAGUE_PATTERN = rf"^\s*(?:{'|'.join(SPORTS)})/{_SLUG.pattern}\s*$"


@dataclass(frozen=True)
class League:
    """One ESPN league: its sport and its slug, as they appear in the API path."""

    sport: str
    slug: str

    @property
    def path(self) -> str:
        return f"{self.sport}/{self.slug}"

    def default_scoreboard_group(self) -> Optional[str]:
        return DEFAULT_SCOREBOARD_GROUPS.get(self.path)


def parse_league(value: object) -> League:
    """A ``sport/league`` path as a :class:`League`; ``ValueError`` names what is wrong."""

    if not isinstance(value, str) or "/" not in value:
        raise ValueError(
            "league must be an ESPN 'sport/league' path, for example "
            "'basketball/mens-college-basketball' or 'football/nfl'"
        )
    sport, _, slug = value.strip().partition("/")
    if sport not in SPORTS:
        raise ValueError(f"league sport must be one of {', '.join(SPORTS)}, not {sport!r}")
    if not _SLUG.fullmatch(slug):
        raise ValueError(f"{slug!r} is not an ESPN league slug")
    return League(sport, slug)


def parse_scoreboard_group(value: object) -> Optional[str]:
    """A scoreboard ``groups=`` id, or ``None`` when none is given."""

    if value is None or value == "":
        return None
    text = str(value).strip()
    if not _GROUP.fullmatch(text):
        raise ValueError(f"scoreboard_group must be an ESPN group number, not {value!r}")
    return text


def _base(league: League) -> str:
    return f"https://{ESPN_HOST}/apis/site/v2/sports/{league.sport}/{league.slug}"


def summary_url(event_id: str, league: League) -> str:
    """The game summary URL for a normalized event id."""

    return f"{_base(league)}/summary?{urlencode({'event': event_id})}"


def scoreboard_url(
    league: League, day: Optional[date] = None, group: Optional[str] = None
) -> str:
    """The league scoreboard; for one ESPN calendar day when ``day`` is given."""

    if day is None:
        return f"{_base(league)}/scoreboard"
    query = {"dates": day.strftime("%Y%m%d"), "limit": str(SCOREBOARD_LIMIT)}
    if group is not None:
        query["groups"] = group
    return f"{_base(league)}/scoreboard?{urlencode(query)}"


_TEAM_ID = re.compile(r"[0-9]{1,10}")
_ATHLETE_ID = re.compile(r"[0-9]{1,12}")


def _core_base(league: League, season: int) -> str:
    return (
        f"https://{ESPN_CORE_HOST}/v2/sports/{league.sport}/leagues/{league.slug}"
        f"/seasons/{season}"
    )


def _team_id(team_id: str) -> str:
    if not _TEAM_ID.fullmatch(team_id):
        raise ValueError(f"{team_id!r} is not an ESPN team id")
    return team_id


def _page(page: int) -> str:
    return urlencode({"limit": str(CORE_PAGE_LIMIT), "page": str(page)})


def league_url(league: League) -> str:
    """The league record, which names the season ESPN considers current."""

    return f"https://{ESPN_CORE_HOST}/v2/sports/{league.sport}/leagues/{league.slug}"


def season_teams_url(league: League, season: int, page: int) -> str:
    """One page of the teams ESPN files under ``season``."""

    return f"{_core_base(league, season)}/teams?{_page(page)}"


def season_groups_url(league: League, season: int, page: int) -> str:
    """One page of the top of the season's group tree (college: Division I and the rest)."""

    return f"{_core_base(league, season)}/types/{REGULAR_SEASON_TYPE}/groups?{_page(page)}"


def group_url(league: League, season: int, season_type: str, group_id: str) -> str:
    """One group (a conference, division or classification) in ``season``."""

    if not _GROUP.fullmatch(season_type) or not _GROUP.fullmatch(group_id):
        raise ValueError(f"{season_type!r}/{group_id!r} is not an ESPN season type and group")
    return f"{_core_base(league, season)}/types/{season_type}/groups/{group_id}"


def group_teams_url(league: League, season: int, group_id: str, page: int) -> str:
    """One page of a top-level group's teams."""

    return f"{group_url(league, season, str(REGULAR_SEASON_TYPE), group_id)}/teams?{_page(page)}"


def season_team_url(league: League, season: int, team_id: str) -> str:
    """A team as of ``season``: names, colors, logo, venue and its group."""

    return f"{_core_base(league, season)}/teams/{_team_id(team_id)}"


def team_events_url(league: League, season: int, team_id: str, page: int) -> str:
    """One page of a team's schedule in ``season``, preseason through postseason."""

    return f"{season_team_url(league, season, team_id)}/events?{_page(page)}"


def roster_url(league: League, season: int, team_id: str) -> str:
    """Every athlete on ``team_id`` in ``season``, as links to season athlete records."""

    return (
        f"{season_team_url(league, season, team_id)}/athletes"
        f"?{urlencode({'limit': str(ROSTER_LIMIT)})}"
    )


def season_athlete_url(league: League, season: int, athlete_id: str) -> str:
    """One athlete as of ``season``: jersey, position, class, size, birthplace."""

    if not _ATHLETE_ID.fullmatch(athlete_id):
        raise ValueError(f"{athlete_id!r} is not an ESPN athlete id")
    return f"{_core_base(league, season)}/athletes/{athlete_id}"


__all__ = [
    "DEFAULT_LEAGUE",
    "DEFAULT_SCOREBOARD_GROUPS",
    "ESPN_CORE_HOST",
    "ESPN_HOST",
    "SCOREBOARD_LIMIT",
    "SPORTS",
    "League",
    "group_teams_url",
    "group_url",
    "league_url",
    "parse_league",
    "parse_scoreboard_group",
    "roster_url",
    "scoreboard_url",
    "season_athlete_url",
    "season_groups_url",
    "season_team_url",
    "season_teams_url",
    "summary_url",
    "team_events_url",
]
