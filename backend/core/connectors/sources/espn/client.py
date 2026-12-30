"""Reads from ESPN, only through the egress guard.

Game summaries and scoreboards come from the site API; season rosters from
ESPN's core API. Every request goes through :func:`lodge_egress.fetch`, which
refuses private addresses, checks the peer the socket actually connected to,
and re-asks the authorizer on every redirect hop. The authorizer here is an
exact-host allowlist of those two hosts over https, so a redirect elsewhere is
refused rather than followed.
"""

from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Final, Optional
from urllib.parse import urlsplit

import httpx
from lodge_egress import fetch as egress_fetch

from backend.core.connectors.sources.errors import parse_retry_after
from backend.core.connectors.sources.espn.game import EspnGameError, normalize_event_id
from backend.core.connectors.sources.espn.leagues import (
    ESPN_CORE_HOST,
    ESPN_HOST,
    SCOREBOARD_LIMIT,
    League,
    group_teams_url,
    group_url,
    league_url,
    roster_url,
    scoreboard_url,
    season_athlete_url,
    season_groups_url,
    season_team_url,
    season_teams_url,
    summary_url,
    team_events_url,
)

ALLOWED_HOSTS: Final = frozenset({ESPN_HOST, ESPN_CORE_HOST})
REQUEST_TIMEOUT_SECONDS: Final = 30.0
# A full game summary or a day's scoreboard is a few MB at most; this bounds a
# misbehaving response without ever cutting a real one short.
MAX_RESPONSE_BYTES: Final = 32 * 1024 * 1024
_RETRY_STATUSES: Final = frozenset({429, 500, 502, 503, 504})
_ATTEMPTS: Final = 3
# A rate limit asking for a longer wait than this fails the sync now rather
# than parking a worker thread; the job's own retry comes back later.
_MAX_RETRY_WAIT_SECONDS: Final = 60.0
# ESPN answers 403 to an address that has asked for a lot in a short time, and
# serves it again some minutes later. A long sync waits that out.
_REFUSED_STATUS: Final = 403
_REFUSED_WAITS: Final = (15.0, 60.0, 180.0)
# A roster is one request per athlete; this many run at once (a 171-athlete
# college football roster loads in about four seconds).
_ROSTER_WORKERS: Final = 8
_ATHLETE_LINK = re.compile(r"/athletes/([0-9]{1,12})(?:[?/]|$)")
_TEAM_LINK = re.compile(r"/teams/([0-9]{1,10})(?:[?/]|$)")
_EVENT_LINK = re.compile(r"/events/([0-9]{1,20})(?:[?/]|$)")
_GROUP_LINK = re.compile(r"/types/([0-9]{1,6})/groups/([0-9]{1,6})(?:[?/]|$)")
_GROUP_ID_LINK = re.compile(r"/groups/([0-9]{1,6})(?:[?/]|$)")
#: A listing longer than this many pages is refused rather than read without end.
_MAX_LISTING_PAGES: Final = 50


class EspnApiError(RuntimeError):
    """ESPN answered with an error status after the retry budget."""

    def __init__(self, status: int, url: str) -> None:
        refused = " (ESPN is refusing requests for now)" if status == _REFUSED_STATUS else ""
        super().__init__(f"ESPN returned HTTP {status} for {url}{refused}")
        self.status = status


class EspnResponseError(RuntimeError):
    """ESPN answered a scoreboard request with something that is not a scoreboard."""


class EspnRosterUnavailable(RuntimeError):
    """ESPN has no usable roster for a team in a season."""


class EspnRosterEmpty(EspnRosterUnavailable):
    """ESPN lists a team in a season but no athletes for it (common below Division I)."""


class EspnDiscoveryError(RuntimeError):
    """ESPN answered a season's team, group or schedule listing with something unusable."""


@dataclass(frozen=True)
class ScoreboardEvent:
    event_id: str
    completed: bool
    status: str


def authorize(url: str) -> bool:
    """Whether a request, or a redirect hop, may go to ``url``."""

    parts = urlsplit(url)
    return parts.scheme == "https" and (parts.hostname or "").lower() in ALLOWED_HOSTS


class _Hold:
    """Holds every ESPN request in this process while ESPN is refusing them.

    A sync has dozens of requests in flight. If only the refused one waited, the
    others would keep ESPN refusing.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._until = 0.0

    def remaining(self) -> float:
        with self._lock:
            return max(0.0, self._until - time.monotonic())

    def extend(self, seconds: float) -> None:
        with self._lock:
            self._until = max(self._until, time.monotonic() + seconds)


_HOLD = _Hold()


def _get_json(
    url: str,
    *,
    on_not_found: Callable[[], Exception],
    on_bad_body: Callable[[str], Exception],
    sleep: Callable[[float], None],
) -> dict[str, Any]:
    for wait in _REFUSED_WAITS:
        if (held := _HOLD.remaining()) > 0:
            sleep(held)
        try:
            return _request_json(
                url, on_not_found=on_not_found, on_bad_body=on_bad_body, sleep=sleep
            )
        except EspnApiError as exc:
            if exc.status != _REFUSED_STATUS:
                raise
            _HOLD.extend(wait)
    if (held := _HOLD.remaining()) > 0:
        sleep(held)
    return _request_json(url, on_not_found=on_not_found, on_bad_body=on_bad_body, sleep=sleep)


def _request_json(
    url: str,
    *,
    on_not_found: Callable[[], Exception],
    on_bad_body: Callable[[str], Exception],
    sleep: Callable[[float], None],
) -> dict[str, Any]:
    for attempt in range(1, _ATTEMPTS + 1):
        try:
            result = egress_fetch(
                url,
                authorizer=authorize,
                headers={"Accept": "application/json"},
                timeout_seconds=REQUEST_TIMEOUT_SECONDS,
                max_bytes=MAX_RESPONSE_BYTES,
            )
        except httpx.TransportError:
            if attempt == _ATTEMPTS:
                raise
            sleep(float(attempt))
            continue
        if result.status in _RETRY_STATUSES and attempt < _ATTEMPTS:
            requested = parse_retry_after(result.headers or {})
            if requested is not None and requested > _MAX_RETRY_WAIT_SECONDS:
                raise EspnApiError(result.status, url)
            sleep(requested if requested is not None else float(attempt))
            continue
        if result.status == 404:
            raise on_not_found()
        if result.status >= 400:
            raise EspnApiError(result.status, url)
        if result.truncated:
            raise on_bad_body(f"the response exceeds the {MAX_RESPONSE_BYTES} byte limit")
        try:
            payload = json.loads(result.body)
        except ValueError as exc:
            raise on_bad_body(f"the response is not JSON: {exc}") from None
        if not isinstance(payload, dict):
            raise on_bad_body("the response is not a JSON object")
        return payload
    raise AssertionError("unreachable")  # pragma: no cover


def fetch_summary(
    event_id: str,
    league: League,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[str, dict[str, Any]]:
    """GET one game summary; return ``(url, parsed JSON object)``.

    Blocking; callers on an event loop run it on a worker thread. An unknown
    event (HTTP 404) is an :class:`EspnGameError` because it is a fact about
    the event, not a transient fault.
    """

    url = summary_url(event_id, league)
    payload = _get_json(
        url,
        on_not_found=lambda: EspnGameError(
            event_id, f"ESPN has no {league.path} game with this event id"
        ),
        on_bad_body=lambda reason: EspnGameError(event_id, f"the summary: {reason}"),
        sleep=sleep,
    )
    return url, payload


def fetch_scoreboard(
    league: League,
    day: date,
    group: Optional[str],
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> list[ScoreboardEvent]:
    """Every game ESPN files under ``day`` in ``league``, final or not."""

    url = scoreboard_url(league, day, group)

    def bad(reason: str) -> Exception:
        return EspnResponseError(f"ESPN {league.path} scoreboard for {day.isoformat()}: {reason}")

    payload = _get_json(
        url,
        on_not_found=lambda: bad(f"ESPN has no league {league.path!r}"),
        on_bad_body=bad,
        sleep=sleep,
    )
    events = payload.get("events")
    if not isinstance(events, list):
        raise bad("the response lists no events")
    if len(events) >= SCOREBOARD_LIMIT:
        raise bad(f"the day lists {len(events)} games, the most one request returns")
    found = []
    for event in events:
        try:
            event_id = normalize_event_id((event or {}).get("id"))
        except ValueError as exc:
            raise bad(str(exc)) from None
        if event_id is None:
            raise bad("an event has no id")
        status = ((event.get("status") or {}).get("type")) or {}
        found.append(ScoreboardEvent(
            event_id=event_id,
            completed=status.get("completed") is True,
            status=str(status.get("detail") or status.get("description") or "unknown status"),
        ))
    return found


def fetch_roster(
    league: League,
    season: int,
    team_id: str,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[str, list[dict[str, Any]]]:
    """Every athlete's record on ``team_id`` as of ``season``; return ``(url, records)``.

    Blocking. A roster ESPN does not have, or cannot give whole, raises
    :class:`EspnRosterUnavailable`; it is never returned in part.
    """

    url = roster_url(league, season, team_id)

    def unavailable(reason: str) -> EspnRosterUnavailable:
        return EspnRosterUnavailable(f"ESPN's {season} roster for team {team_id}: {reason}")

    listing = _get_json(
        url, on_not_found=lambda: unavailable("not found"), on_bad_body=unavailable, sleep=sleep
    )
    items, count = listing.get("items"), listing.get("count")
    if not isinstance(items, list):
        raise unavailable("the response lists no athletes")
    if not items:
        raise EspnRosterEmpty(f"ESPN has no {season} roster for team {team_id}")
    if isinstance(count, int) and count > len(items):
        raise unavailable(f"it lists {count} athletes, more than one request returns")
    athlete_ids = []
    for item in items:
        link = item.get("$ref") if isinstance(item, dict) else None
        match = _ATHLETE_LINK.search(link) if isinstance(link, str) else None
        if match is None:
            raise unavailable("an entry has no athlete link")
        athlete_ids.append(match.group(1))

    def athlete(athlete_id: str) -> dict[str, Any]:
        record = _get_json(
            season_athlete_url(league, season, athlete_id),
            on_not_found=lambda: unavailable(f"athlete {athlete_id} not found"),
            on_bad_body=lambda reason: unavailable(f"athlete {athlete_id}: {reason}"),
            sleep=sleep,
        )
        if str(record.get("id")) != athlete_id:
            raise unavailable(f"athlete {athlete_id} answered as {record.get('id')!r}")
        return record

    with ThreadPoolExecutor(max_workers=_ROSTER_WORKERS) as pool:
        # ESPN can list an athlete twice; each is fetched once, in listed order.
        return url, list(pool.map(athlete, dict.fromkeys(athlete_ids)))


def _discovery_json(url: str, what: str, sleep: Callable[[float], None]) -> dict[str, Any]:
    def bad(reason: str) -> Exception:
        return EspnDiscoveryError(f"ESPN {what}: {reason}")

    return _get_json(url, on_not_found=lambda: bad("not found"), on_bad_body=bad, sleep=sleep)


def _listed_ids(
    url_for_page: Callable[[int], str],
    link: re.Pattern[str],
    what: str,
    sleep: Callable[[float], None],
) -> list[str]:
    """Every id a paged core API listing links to, in listed order, each once.

    The listing must account for every entry it counts: a page that is short
    of ESPN's own count fails rather than returning part of the list.
    """

    ids: dict[str, None] = {}
    page, pages, count, listed = 1, 1, 0, 0
    while page <= pages:
        listing = _discovery_json(url_for_page(page), what, sleep)
        items, listed_count = listing.get("items"), listing.get("count")
        page_count = listing.get("pageCount") or 1
        if (not isinstance(items, list) or not isinstance(listed_count, int)
                or not isinstance(page_count, int)):
            raise EspnDiscoveryError(f"ESPN {what}: the response is not a listing")
        count, pages = listed_count, page_count
        if pages > _MAX_LISTING_PAGES:
            raise EspnDiscoveryError(f"ESPN {what}: {pages} pages, more than {_MAX_LISTING_PAGES}")
        for item in items:
            ref = item.get("$ref") if isinstance(item, dict) else None
            match = link.search(ref) if isinstance(ref, str) else None
            if match is None:
                raise EspnDiscoveryError(f"ESPN {what}: an entry has no link")
            ids[match.group(1)] = None
            listed += 1
        page += 1
    if listed < count:
        raise EspnDiscoveryError(f"ESPN {what}: it counts {count} entries but lists {listed}")
    return list(ids)


def fetch_current_season(league: League, *, sleep: Callable[[float], None] = time.sleep) -> int:
    """The season year ESPN considers current for ``league``."""

    record = _discovery_json(league_url(league), f"{league.path} league", sleep)
    year = (record.get("season") or {}).get("year")
    if isinstance(year, bool) or not isinstance(year, int) or not 1900 <= year <= 2200:
        raise EspnDiscoveryError(f"ESPN {league.path} league: no current season ({year!r})")
    return year


def fetch_season_team_ids(
    league: League, season: int, *, sleep: Callable[[float], None] = time.sleep
) -> list[str]:
    """Every team ESPN files under ``season``, ordered by id.

    ESPN's season team list can miss teams its group tree has (a school new
    to Division I), so the list is the union of both.
    """

    what = f"{league.path} {season} teams"
    found = set(_listed_ids(lambda page: season_teams_url(league, season, page),
                            _TEAM_LINK, what, sleep))
    groups = _listed_ids(lambda page: season_groups_url(league, season, page),
                         _GROUP_ID_LINK, f"{league.path} {season} groups", sleep)
    for group_id in groups:
        found.update(_listed_ids(lambda page: group_teams_url(league, season, group_id, page),
                                 _TEAM_LINK, f"{what} in group {group_id}", sleep))
    return sorted(found, key=int)


def fetch_season_team(
    league: League, season: int, team_id: str, *, sleep: Callable[[float], None] = time.sleep
) -> tuple[str, dict[str, Any]]:
    """A team's record as of ``season``; return ``(url, record)``."""

    url = season_team_url(league, season, team_id)
    record = _discovery_json(url, f"{league.path} {season} team {team_id}", sleep)
    if str(record.get("id")) != team_id:
        raise EspnDiscoveryError(
            f"ESPN {league.path} {season} team {team_id} answered as {record.get('id')!r}"
        )
    return url, record


def group_link(ref: Any) -> Optional[tuple[str, str]]:
    """``(season_type, group_id)`` from a team record's group link, if it has one."""

    match = _GROUP_LINK.search(ref) if isinstance(ref, str) else None
    return (match.group(1), match.group(2)) if match else None


def fetch_group(
    league: League,
    season: int,
    season_type: str,
    group_id: str,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """One group's record: its name, short name and whether it is a conference."""

    return _discovery_json(group_url(league, season, season_type, group_id),
                           f"{league.path} {season} group {group_id}", sleep)


def fetch_team_event_ids(
    league: League, season: int, team_id: str, *, sleep: Callable[[float], None] = time.sleep
) -> list[str]:
    """Every event id on a team's ``season`` schedule, preseason through postseason."""

    return _listed_ids(lambda page: team_events_url(league, season, team_id, page),
                       _EVENT_LINK, f"{league.path} {season} schedule of team {team_id}", sleep)


def check_reachable(league: League) -> None:
    """Raise unless ESPN's ``league`` scoreboard answers through the guard."""

    url = scoreboard_url(league)
    result = egress_fetch(
        url,
        authorizer=authorize,
        method="HEAD",
        timeout_seconds=10.0,
        max_bytes=0,
    )
    if result.status >= 400:
        raise EspnApiError(result.status, url)


__all__ = [
    "ALLOWED_HOSTS",
    "EspnApiError",
    "EspnDiscoveryError",
    "EspnResponseError",
    "EspnRosterEmpty",
    "EspnRosterUnavailable",
    "ScoreboardEvent",
    "authorize",
    "check_reachable",
    "fetch_current_season",
    "fetch_group",
    "fetch_roster",
    "fetch_season_team",
    "fetch_season_team_ids",
    "fetch_scoreboard",
    "fetch_summary",
    "fetch_team_event_ids",
    "group_link",
]
