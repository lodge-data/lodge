"""ESPN season rosters: the core API fetch, roster rows, the per-sync cache, the sync.

Fixtures are small synthetic rosters in the ESPN core API's shape (the keys the
connector reads) for both teams of game 400000001, and one MLB and one NHL team. No test touches the
network.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.espn import EspnGamesUnavailable, EspnSource
from backend.core.connectors.sources.espn import client as espn_client
from backend.core.connectors.sources.espn import source as espn_source
from backend.core.connectors.sources.espn.client import (
    EspnRosterUnavailable,
    authorize,
    fetch_roster,
)
from backend.core.connectors.sources.espn.config import table_names
from backend.core.connectors.sources.espn.game import EspnGameError
from backend.core.connectors.sources.espn.leagues import (
    parse_league,
    roster_url,
    season_athlete_url,
    summary_url,
)
from backend.core.connectors.sources.espn.rosters import (
    ROSTER_COLUMNS,
    RosterCache,
    game_season,
    roster_rows,
)

pytestmark = pytest.mark.unit

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "espn"
MEN = parse_league("basketball/mens-college-basketball")
EVENT, LAKEMONT, NORTHFIELD = "400000001", "902", "901"
TODAY = date(2026, 11, 7)


def _summary() -> dict[str, Any]:
    return json.loads((_FIXTURES / f"summary_{EVENT}.json").read_text())


def _roster(name: str) -> dict[str, Any]:
    return json.loads((_FIXTURES / f"roster_{name}.json").read_text())


def _result(status: int, payload: Any) -> SimpleNamespace:
    return SimpleNamespace(
        status=status, body=json.dumps(payload).encode(), headers={}, truncated=False, url=""
    )


def _listing(athletes: list[dict[str, Any]], **over: Any) -> dict[str, Any]:
    base = "http://sports.core.api.espn.com/v2/sports/basketball/leagues/x/seasons/2024"
    return {
        "count": len(athletes),
        "pageCount": 1,
        **over,
        "items": [
            {"$ref": f"{base}/athletes/{athlete['id']}?lang=en&region=us"} for athlete in athletes
        ],
    }


def _serve(monkeypatch, listing: dict[str, Any], by_url: dict[str, Any]) -> list[str]:
    """Answer the Lakemont 2024 listing with ``listing`` and athlete URLs from ``by_url``."""

    requested: list[str] = []

    def fake_fetch(url: str, **kwargs: Any) -> SimpleNamespace:
        requested.append(url)
        assert kwargs["authorizer"](url) is True
        if url == roster_url(MEN, 2024, LAKEMONT):
            return _result(200, listing)
        return _result(200, by_url[url]) if url in by_url else _result(404, {})

    monkeypatch.setattr(espn_client, "egress_fetch", fake_fetch)
    return requested


# -- fetching a season roster ---------------------------------------------------


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        (roster_url(MEN, 2024, LAKEMONT), True),
        ("http://sports.core.api.espn.com/v2/x", False),
        ("https://sports.core.api.espn.com.evil.example/v2/x", False),
    ],
)
def test_the_core_api_host_is_allowed_over_https_only(url: str, allowed: bool) -> None:
    assert authorize(url) is allowed


def test_fetch_lists_the_season_then_reads_each_athlete_by_id(monkeypatch) -> None:
    athletes = _roster(f"mens-college-basketball_2024_{LAKEMONT}")["athletes"]
    listing = _listing(athletes)
    listing["items"].append(listing["items"][0])  # ESPN repeats an athlete
    requested = _serve(
        monkeypatch, listing, {season_athlete_url(MEN, 2024, a["id"]): a for a in athletes}
    )

    url, records = fetch_roster(MEN, 2024, LAKEMONT, sleep=lambda _: None)

    assert url == roster_url(MEN, 2024, LAKEMONT) == requested[0]
    assert url.startswith(
        "https://sports.core.api.espn.com/v2/sports/basketball/leagues/"
        "mens-college-basketball/seasons/2024/teams/902/athletes"
    )
    # Athletes are fetched over https by id, never by following ESPN's http links.
    assert sorted(requested[1:]) == sorted(season_athlete_url(MEN, 2024, a["id"]) for a in athletes)
    assert [record["id"] for record in records] == [a["id"] for a in athletes]


@pytest.mark.parametrize(
    ("listing", "message"),
    [
        ({"count": 0, "items": []}, "ESPN has no 2024 roster for team 902"),
        ({"items": None}, "lists no athletes"),
        ({"count": 30, "items": [{"$ref": ".../athletes/1"}]}, "lists 30 athletes"),
        ({"count": 1, "items": [{"$ref": ".../teams/902"}]}, "has no athlete link"),
    ],
)
def test_a_roster_espn_cannot_give_whole_is_unavailable(monkeypatch, listing, message) -> None:
    _serve(monkeypatch, listing, {})
    with pytest.raises(EspnRosterUnavailable, match=message):
        fetch_roster(MEN, 2024, LAKEMONT, sleep=lambda _: None)


def test_an_athlete_answering_as_someone_else_is_refused(monkeypatch) -> None:
    athlete = _roster(f"mens-college-basketball_2024_{LAKEMONT}")["athletes"][0]
    _serve(
        monkeypatch,
        _listing([athlete]),
        {season_athlete_url(MEN, 2024, athlete["id"]): {**athlete, "id": "999"}},
    )
    with pytest.raises(EspnRosterUnavailable, match="answered as '999'"):
        fetch_roster(MEN, 2024, LAKEMONT, sleep=lambda _: None)


def test_ids_that_are_not_numbers_never_reach_a_url() -> None:
    with pytest.raises(ValueError, match="not an ESPN team id"):
        roster_url(MEN, 2024, "902/../../x")
    with pytest.raises(ValueError, match="not an ESPN athlete id"):
        season_athlete_url(MEN, 2024, "1?x=y")


# -- roster rows -----------------------------------------------------------------


def test_a_college_roster_row_keeps_the_season_and_labels_todays_values() -> None:
    athletes = _roster(f"mens-college-basketball_2024_{LAKEMONT}")["athletes"]
    rows = roster_rows(MEN, 2024, LAKEMONT, athletes, TODAY)

    assert all(tuple(row) == ROSTER_COLUMNS for row in rows)
    assert len(rows) == 5
    assert {row["athlete_name"] for row in rows} >= {
        "Wyatt Fernhollow",
        "Oren Thornfield",
        "Tobin Foxglove",
    }
    guard = next(row for row in rows if row["athlete_name"] == "Ivo Nettlebrook")
    # A freshman in 2023-24: ESPN's class and jersey are today's, hence current_*.
    assert (guard["season"], guard["espn_team_id"]) == (2024, LAKEMONT)
    assert guard["current_class_year"] == "Senior"
    assert guard["current_as_of"] == "2026-11-07"
    assert (guard["current_height_inches"], guard["current_display_height"]) == (
        77.0,
        "6' 5\"",
    )
    assert (guard["birth_city"], guard["birth_state"]) == ("Fairhollow", "MI")
    assert guard["bats"] is None and guard["shoots"] is None


def test_pro_rosters_carry_handedness() -> None:
    mlb, nhl = parse_league("baseball/mlb"), parse_league("hockey/nhl")
    pitcher = roster_rows(mlb, 2026, "1", _roster("mlb_2026_1")["athletes"], TODAY)[0]
    assert (pitcher["athlete_name"], pitcher["bats"], pitcher["throws"]) == (
        "Calix Fernhollow",
        "L",
        "L",
    )
    assert pitcher["date_of_birth"] == "2000-01-01" and pitcher["current_class_year"] is None
    skater = roster_rows(nhl, 2026, "2", _roster("nhl_2026_2")["athletes"], TODAY)[0]
    assert (skater["athlete_name"], skater["shoots"]) == ("Dario Foxglove", "L")


def test_the_season_comes_from_the_game_summary() -> None:
    assert game_season(EVENT, _summary()) == 2024
    payload = _summary()
    payload["header"]["season"] = {"year": "2024"}
    with pytest.raises(EspnGameError, match="names no season year"):
        game_season(EVENT, payload)


# -- the per-sync cache ------------------------------------------------------------


def _fake_rosters(monkeypatch, missing_team: str | None = None) -> list[tuple[int, str]]:
    """Serve the synthetic college rosters; ``missing_team`` has none. Returns each fetch."""

    fetched: list[tuple[int, str]] = []

    def fetch(league, season, team_id):
        fetched.append((season, team_id))
        if team_id == missing_team:
            raise EspnRosterUnavailable(f"ESPN has no {season} roster for team {team_id}")
        name = f"mens-college-basketball_{season}_{team_id}"
        return roster_url(league, season, team_id), _roster(name)["athletes"]

    monkeypatch.setattr(espn_client, "fetch_roster", fetch)
    return fetched


def test_each_team_season_is_fetched_once_and_a_missing_one_fails_each_game(monkeypatch):
    fetched = _fake_rosters(monkeypatch, missing_team=NORTHFIELD)
    cache = RosterCache(MEN)

    for _ in range(2):
        with pytest.raises(EspnGameError, match="ESPN has no 2024 roster for team 901"):
            cache.for_game(EVENT, _summary())
    assert fetched == [(2024, LAKEMONT), (2024, NORTHFIELD)]


# -- the sync --------------------------------------------------------------------


def _patch_game(monkeypatch, missing_team: str | None = None) -> None:
    monkeypatch.setattr(
        espn_source,
        "fetch_summary",
        lambda event_id, league: (summary_url(event_id, league), _summary()),
    )
    _fake_rosters(monkeypatch, missing_team)


async def _drain(source: EspnSource) -> None:
    (stream,) = source.streams()
    _ = [record async for record in stream.read_records(SyncMode.FULL_REFRESH)]


@pytest.mark.asyncio
async def test_a_named_rosters_table_loads_both_teams_of_each_game(monkeypatch) -> None:
    _patch_game(monkeypatch)
    source = EspnSource({}, {"seed_items": [EVENT], "rosters_table_name": "rosters"})

    await _drain(source)

    (game,) = source._games
    assert [(r.season, r.team_id, len(r.rows)) for r in game.rosters] == [
        (2024, LAKEMONT, 5),
        (2024, NORTHFIELD, 4),
    ]
    assert table_names({"seed_items": [EVENT], "rosters_table_name": "rosters"}) == [
        "espn_plays",
        "espn_games",
        "rosters",
    ]


@pytest.mark.asyncio
async def test_a_missing_roster_fails_or_skips_the_game_like_any_missing_table(monkeypatch):
    _patch_game(monkeypatch, missing_team=NORTHFIELD)
    config = {"seed_items": [EVENT], "rosters_table_name": "rosters"}
    with pytest.raises(EspnGamesUnavailable, match="no 2024 roster for team 901"):
        await _drain(EspnSource({}, config))

    # Skipping leaves out games, never every game silently.
    with pytest.raises(EspnGamesUnavailable, match="no 2024 roster for team 901"):
        await _drain(EspnSource({}, {**config, "incomplete_games": "skip"}))
