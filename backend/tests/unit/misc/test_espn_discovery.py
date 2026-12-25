"""ESPN season discovery: listings, team-season rows, discovery, config and the season sync.

Fixtures are small synthetic records in the ESPN core API's shape (two teams
and their conferences, with the keys the connector reads) and the synthetic
summaries the game tests use. No test touches the network.
"""

from __future__ import annotations

import dataclasses
import json
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.espn import EspnConfigError, EspnGamesUnavailable, EspnSource
from backend.core.connectors.sources.espn import client as espn_client
from backend.core.connectors.sources.espn import season_sync as espn_season_sync
from backend.core.connectors.sources.espn import source as espn_source
from backend.core.connectors.sources.espn.client import (
    EspnDiscoveryError,
    EspnRosterEmpty,
    EspnRosterUnavailable,
    fetch_current_season,
    fetch_season_team_ids,
    fetch_team_event_ids,
    group_link,
)
from backend.core.connectors.sources.espn.config import (
    MAX_SEASONS_PER_SYNC,
    parse_config,
    table_names,
)
from backend.core.connectors.sources.espn.discovery import (
    TEAM_SEASON_COLUMNS,
    DiscoveredTeam,
    SeasonDiscovery,
    discover_season,
    team_row,
    team_season_row,
)
from backend.core.connectors.sources.espn.leagues import (
    group_teams_url,
    group_url,
    league_url,
    parse_league,
    season_groups_url,
    season_team_url,
    season_teams_url,
    summary_url,
    team_events_url,
)
from backend.core.connectors.sources.espn.rosters import TeamRoster
from backend.core.connectors.sources.espn.season_sync import EspnRostersUnavailable

pytestmark = pytest.mark.unit

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "espn"
MEN = parse_league("basketball/mens-college-basketball")
EVENT = "400000001"
CORE = "http://sports.core.api.espn.com/v2/sports/basketball/leagues/mens-college-basketball"


def _fixture(name: str) -> dict[str, Any]:
    return json.loads((_FIXTURES / f"{name}.json").read_text())


def _team(team_id: str) -> dict[str, Any]:
    return _fixture(f"season_team_mens-college-basketball_2024_{team_id}")


def _result(status: int, payload: Any) -> SimpleNamespace:
    return SimpleNamespace(
        status=status, body=json.dumps(payload).encode(), headers={}, truncated=False, url=""
    )


def _listing(refs: list[str], *, count: int | None = None, pages: int = 1) -> dict[str, Any]:
    return {
        "count": len(refs) if count is None else count,
        "pageCount": pages,
        "items": [{"$ref": ref} for ref in refs],
    }


def _team_refs(*ids: str) -> list[str]:
    return [f"{CORE}/seasons/2024/teams/{team_id}?lang=en&region=us" for team_id in ids]


def _serve(monkeypatch, by_url: dict[str, Any]) -> list[str]:
    requested: list[str] = []

    def fake_fetch(url: str, **kwargs: Any) -> SimpleNamespace:
        requested.append(url)
        assert kwargs["authorizer"](url) is True
        return _result(200, by_url[url]) if url in by_url else _result(404, {})

    monkeypatch.setattr(espn_client, "egress_fetch", fake_fetch)
    return requested


# -- URLs -----------------------------------------------------------------------


def test_discovery_urls_are_https_core_api_paths_built_from_validated_ids() -> None:
    base = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/mens-college-basketball"
    assert league_url(MEN) == base
    assert season_teams_url(MEN, 2024, 2) == f"{base}/seasons/2024/teams?limit=1000&page=2"
    assert season_groups_url(MEN, 2024, 1) == (
        f"{base}/seasons/2024/types/2/groups?limit=1000&page=1"
    )
    assert group_teams_url(MEN, 2024, "50", 1) == (
        f"{base}/seasons/2024/types/2/groups/50/teams?limit=1000&page=1"
    )
    assert group_url(MEN, 2024, "3", "7") == f"{base}/seasons/2024/types/3/groups/7"
    assert season_team_url(MEN, 2024, "902") == f"{base}/seasons/2024/teams/902"
    assert team_events_url(MEN, 2024, "902", 1) == (
        f"{base}/seasons/2024/teams/902/events?limit=1000&page=1"
    )
    for bad in ("../1", "27 5", ""):
        with pytest.raises(ValueError):
            season_team_url(MEN, 2024, bad)
    with pytest.raises(ValueError):
        group_url(MEN, 2024, "3", "7/../../x")


def test_group_link_reads_the_season_type_and_group_from_a_team_record() -> None:
    assert group_link(_team("902")["groups"]["$ref"]) == ("3", "7")
    assert group_link("https://example.com/groups/7") is None
    assert group_link(None) is None


# -- listings -------------------------------------------------------------------


def test_season_teams_join_the_season_list_with_every_top_group_page_by_page(monkeypatch):
    groups = [f"{CORE}/seasons/2024/types/2/groups/{g}?lang=en" for g in ("50", "51")]
    requested = _serve(
        monkeypatch,
        {
            season_teams_url(MEN, 2024, 1): _listing(_team_refs("902", "1"), count=3, pages=2),
            season_teams_url(MEN, 2024, 2): _listing(_team_refs("100"), count=3, pages=2),
            season_groups_url(MEN, 2024, 1): _listing(groups),
            # Group 50 has a school the season list misses (new to Division I).
            group_teams_url(MEN, 2024, "50", 1): _listing(_team_refs("902", "2511")),
            group_teams_url(MEN, 2024, "51", 1): _listing(_team_refs("1", "100")),
        },
    )

    assert fetch_season_team_ids(MEN, 2024, sleep=lambda _: None) == ["1", "100", "902", "2511"]
    # Teams are read by id over https, never by following ESPN's http links.
    assert all(url.startswith("https://") for url in requested)


@pytest.mark.parametrize(
    ("listing", "message"),
    [
        (_listing(_team_refs("1"), count=2), "counts 2 entries but lists 1"),
        ({"items": None, "count": 1}, "not a listing"),
        (_listing(["https://example.com/nothing"]), "an entry has no link"),
        (_listing(_team_refs("1"), pages=51), "51 pages"),
    ],
)
def test_a_listing_espn_cannot_give_whole_is_refused(monkeypatch, listing, message) -> None:
    _serve(monkeypatch, {season_teams_url(MEN, 2024, 1): listing})
    with pytest.raises(EspnDiscoveryError, match=message):
        fetch_season_team_ids(MEN, 2024, sleep=lambda _: None)


def test_an_unknown_season_is_a_discovery_error(monkeypatch) -> None:
    _serve(monkeypatch, {})
    with pytest.raises(EspnDiscoveryError, match="2024 teams: not found"):
        fetch_season_team_ids(MEN, 2024, sleep=lambda _: None)


def test_a_team_schedule_lists_each_event_once(monkeypatch) -> None:
    refs = [f"{CORE}/events/{e}?lang=en" for e in ("400000001", "400000005", "400000001")]
    _serve(monkeypatch, {team_events_url(MEN, 2024, "902", 1): _listing(refs)})

    assert fetch_team_event_ids(MEN, 2024, "902", sleep=lambda _: None) == [
        "400000001",
        "400000005",
    ]


def test_the_current_season_is_the_league_records(monkeypatch) -> None:
    _serve(monkeypatch, {league_url(MEN): {"season": {"year": 2027}}})
    assert fetch_current_season(MEN, sleep=lambda _: None) == 2027
    for season in ({}, {"year": -1}, {"year": "2027"}):
        _serve(monkeypatch, {league_url(MEN): {"season": season}})
        with pytest.raises(EspnDiscoveryError, match="no current season"):
            fetch_current_season(MEN, sleep=lambda _: None)


# -- team-season rows -----------------------------------------------------------


def test_a_team_season_row_carries_that_seasons_conference_and_venue() -> None:
    row = team_season_row(
        MEN, 2024, "902", _team("902"), _fixture("group_mens-college-basketball_2024_3_7")
    )

    assert tuple(row) == TEAM_SEASON_COLUMNS
    assert row == {
        "league": "mens-college-basketball",
        "season": 2024,
        "espn_team_id": "902",
        "display_name": "Lakemont Herons",
        "short_name": "Lakemont",
        "location": "Lakemont",
        "team_name": "Herons",
        "abbreviation": "LKH",
        "slug": "lakemont-herons",
        "color": "a00000",
        "alternate_color": "ffffff",
        "logo_url": "https://a.espncdn.com/i/teamlogos/ncaa/500/902.png",
        "is_active": True,
        "group_id": "7",
        "group_name": "Northern Conference",
        "group_short_name": "Northern",
        "group_is_conference": True,
        "venue_name": "Heron Hall",
        "venue_city": "Lakemont",
        "venue_state": "WI",
    }


def test_a_team_without_group_or_venue_leaves_those_columns_empty() -> None:
    record = {"id": "9", "displayName": "Somewhere Tech", "isActive": "yes"}
    row = team_season_row(MEN, 2024, "9", record, None)
    assert row["display_name"] == "Somewhere Tech"
    assert [
        row[c]
        for c in (
            "group_id",
            "group_name",
            "group_is_conference",
            "venue_name",
            "logo_url",
            "is_active",
        )
    ] == [None] * 6


def test_the_teams_table_row_matches_a_games_team_row_and_needs_a_name() -> None:
    assert team_row(MEN, "902", _team("902")) == {
        "league": "mens-college-basketball",
        "espn_team_id": "902",
        "name": "Lakemont Herons",
        "abbreviation": "LKH",
        "color": "a00000",
    }
    with pytest.raises(EspnDiscoveryError, match="team 9 has no display name"):
        team_row(MEN, "9", {"id": "9"})


# -- discovering a season -------------------------------------------------------


def _fake_espn(
    monkeypatch, *, rosters: dict[str, Any], schedules: dict[str, list[str]], teams: list[str]
) -> dict[str, int]:
    calls = {"groups": 0}
    lock = threading.Lock()

    def fetch_group(league, season, season_type, group_id):
        with lock:
            calls["groups"] += 1
        return _fixture(f"group_mens-college-basketball_2024_{season_type}_{group_id}")

    def fetch_roster(league, season, team_id):
        found = rosters[team_id]
        if isinstance(found, Exception):
            raise found
        return f"roster:{team_id}", found

    monkeypatch.setattr(espn_client, "fetch_season_team_ids", lambda league, season: teams)
    monkeypatch.setattr(
        espn_client,
        "fetch_season_team",
        lambda league, season, team_id: (f"team:{team_id}", _team(team_id)),
    )
    monkeypatch.setattr(espn_client, "fetch_group", fetch_group)
    monkeypatch.setattr(espn_client, "fetch_roster", fetch_roster)
    monkeypatch.setattr(
        espn_client, "fetch_team_event_ids", lambda league, season, team_id: schedules[team_id]
    )
    return calls


def test_discovery_reads_every_teams_record_roster_and_schedule(monkeypatch) -> None:
    athletes = _fixture("roster_mens-college-basketball_2024_902")["athletes"]
    calls = _fake_espn(
        monkeypatch,
        teams=["901", "902"],
        rosters={"902": athletes, "901": EspnRosterEmpty("no roster")},
        schedules={"902": ["400000001", "9"], "901": ["400000001", "10"]},
    )
    progress: list[tuple[int, int]] = []

    found = discover_season(
        MEN,
        2024,
        rosters=True,
        events=True,
        raise_if_cancelled=lambda: None,
        report=lambda done, total: progress.append((done, total)),
    )

    assert [team.team_id for team in found.teams] == ["901", "902"]
    assert found.teams[1].url == "team:902"
    assert found.teams[1].team_season["group_name"] == "Northern Conference"
    assert found.teams[0].team_season["group_name"] == "Southern Conference"
    assert calls["groups"] == 2
    assert [(r.team_id, len(r.rows)) for r in found.rosters] == [("902", len(athletes))]
    assert found.rosters[0].url == "roster:902"
    assert found.without_roster == ["901"]
    assert found.roster_failures == []
    assert found.event_ids == ["9", "10", "400000001"]
    assert progress == [(1, 2), (2, 2)]


def test_a_roster_espn_lists_but_cannot_give_is_a_failure_not_an_empty_roster(monkeypatch):
    _fake_espn(
        monkeypatch,
        teams=["902"],
        schedules={"902": []},
        rosters={"902": EspnRosterUnavailable("athlete 5 not found")},
    )

    found = discover_season(
        MEN,
        2024,
        rosters=True,
        events=False,
        raise_if_cancelled=lambda: None,
        report=lambda *_: None,
    )

    assert found.without_roster == []
    assert found.roster_failures == [
        {"season": "2024", "team_id": "902", "reason": "athlete 5 not found"}
    ]
    assert found.event_ids == []


def test_discovery_reads_no_roster_or_schedule_it_was_not_asked_for(monkeypatch) -> None:
    _fake_espn(monkeypatch, teams=["902"], rosters={}, schedules={})

    found = discover_season(
        MEN,
        2024,
        rosters=False,
        events=False,
        raise_if_cancelled=lambda: None,
        report=lambda *_: None,
    )

    assert [team.team_id for team in found.teams] == ["902"]
    assert found.rosters == [] and found.event_ids == []


def test_cancel_stops_discovery(monkeypatch) -> None:
    _fake_espn(monkeypatch, teams=["901", "902"], rosters={}, schedules={})

    class Cancelled(Exception):
        pass

    def cancel() -> None:
        raise Cancelled()

    with pytest.raises(Cancelled):
        discover_season(
            MEN,
            2024,
            rosters=False,
            events=False,
            raise_if_cancelled=cancel,
            report=lambda *_: None,
        )


# -- config ---------------------------------------------------------------------


def _season_config(**over: Any) -> dict[str, Any]:
    return {"seed_mode": "season", "seasons": [2024], **over}


def test_a_season_sync_skips_games_espn_never_filed_unless_told_to_fail() -> None:
    assert parse_config(_season_config()).incomplete_games == "skip"
    assert parse_config(_season_config(incomplete_games="fail")).incomplete_games == "fail"
    assert parse_config({"seed_items": [EVENT]}).incomplete_games == "fail"


def test_seasons_are_years_or_current_each_once() -> None:
    assert parse_config(_season_config(seasons=[2024, "2023", " Current ", 2024])).seasons == (
        2024,
        2023,
        "current",
    )


@pytest.mark.parametrize(
    ("seasons", "message"),
    [
        (None, "seasons must list"),
        ([], "seasons must list"),
        (["last year"], "is not a season"),
        ([True], "is not a season"),
        ([1850], "is not a season"),
        ([2024.5], "is not a season"),
        (list(range(2000, 2001 + MAX_SEASONS_PER_SYNC)), "more than the 5"),
    ],
)
def test_bad_seasons_are_refused(seasons, message) -> None:
    with pytest.raises(EspnConfigError, match=message):
        parse_config(_season_config(seasons=seasons))


def test_a_season_sync_without_games_writes_only_its_named_team_tables() -> None:
    config = _season_config(
        load_games=False, rosters_table_name="rosters", team_seasons_table_name="team_seasons"
    )
    settings = parse_config(config)
    assert settings.include_plays is False
    assert table_names(config) == ["rosters", "team_seasons"]


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({"seed_items": [EVENT], "load_games": False}, "only with seed_mode 'season'"),
        ({"seed_items": [EVENT], "team_seasons_table_name": "t"}, "needs seed_mode 'season'"),
        (_season_config(load_games=False), "name a teams, team seasons or rosters table"),
        (
            _season_config(load_games=False, teams_table_name="t", player_stats_table_name="s"),
            "come from games",
        ),
        (_season_config(load_games="no"), "load_games must be true or false"),
        (_season_config(teams_table_name="x", team_seasons_table_name="x"), "distinct"),
    ],
)
def test_season_options_that_cannot_work_are_refused(config, message) -> None:
    with pytest.raises(EspnConfigError, match=message):
        parse_config(config)


def test_seasons_are_part_of_the_connector_scope() -> None:
    assert "seasons" in EspnSource.SCOPE_FIELDS
    assert EspnSource.predict_table_names(_season_config(team_seasons_table_name="ts")) == [
        "espn_plays",
        "espn_games",
        "ts",
    ]


# -- the season sync ------------------------------------------------------------


class _Writer:
    def __init__(self) -> None:
        self.writes: list[dict[str, list[Any]]] = []

    def write(self, *, games=(), rosters=(), teams=()) -> None:
        self.writes.append({"games": list(games), "rosters": list(rosters), "teams": list(teams)})

    def tables(self) -> list[dict[str, Any]]:
        return [{"display_name": "espn_games", "rows": 1}]


def _discovered(season: int, event_ids: list[str], **over: Any) -> SeasonDiscovery:
    team = DiscoveredTeam(
        season=season,
        team_id="902",
        url="team:902",
        team_season={"season": season},
        team={"espn_team_id": "902"},
    )
    roster = TeamRoster(
        "mens-college-basketball", season, "902", "roster:902", ({"athlete_id": "1"},)
    )
    return SeasonDiscovery(
        season=season, teams=[team], rosters=[roster], event_ids=event_ids, **over
    )


def _season_source(
    monkeypatch, config: dict[str, Any], *, discovered: dict[int, Any], summaries: dict[str, Any]
) -> tuple[EspnSource, _Writer]:
    def discover(league, season, *, rosters, events, raise_if_cancelled, report):
        report(1, 1)
        found = discovered[season]
        # Like real discovery, a season read without games lists none.
        return found if events else dataclasses.replace(found, event_ids=[])

    def fetch_summary(event_id, league):
        found = summaries[event_id]
        if isinstance(found, Exception):
            raise found
        return summary_url(event_id, league), found

    monkeypatch.setattr(espn_season_sync, "discover_season", discover)
    monkeypatch.setattr(espn_client, "fetch_summary", fetch_summary)
    monkeypatch.setattr(espn_client, "fetch_current_season", lambda league: 2027)
    writer = _Writer()
    monkeypatch.setattr(espn_source, "EspnTableWriter", lambda settings, **kwargs: writer)
    source = EspnSource({}, config)
    source.bind_runtime(session_factory=lambda: None, connector=object())  # type: ignore[arg-type]
    return source, writer


async def _drain(source: EspnSource) -> list[dict[str, Any]]:
    (stream,) = source.streams()
    return [record.data async for record in stream.read_records(SyncMode.FULL_REFRESH)]


def _summary(name: str = EVENT) -> dict[str, Any]:
    return _fixture(f"summary_{name}")


@pytest.mark.asyncio
async def test_a_season_sync_writes_teams_and_rosters_then_games_in_batches(monkeypatch):
    monkeypatch.setattr(espn_season_sync, "GAME_BATCH", 1)
    source, writer = _season_source(
        monkeypatch,
        _season_config(
            seasons=["current", 2024],
            rosters_table_name="rosters",
            teams_table_name="teams",
            incomplete_games="skip",
        ),
        discovered={2024: _discovered(2024, [EVENT, "1", "2"]), 2027: _discovered(2027, [])},
        summaries={
            EVENT: _summary(),
            "1": _summary("scheduled"),
            "2": espn_client.EspnGameError("2", "ESPN has no game with this event id"),
        },
    )
    progress: list[dict[str, Any]] = []
    source.set_progress_reporter(progress.append)

    records = await _drain(source)

    assert len(records) == 40
    # Seasons in order: each season's teams and rosters, then a write per batch
    # that loaded a game (the scheduled and the failed game load none).
    shapes = [
        (len(w["teams"]), len(w["rosters"]), [g.event_id for g in w["games"]])
        for w in writer.writes
    ]
    assert shapes == [(1, 1, []), (0, 0, [EVENT]), (1, 1, [])]
    (game,) = writer.writes[1]["games"]
    # A discovered game adds no per-game teams or rosters: the season's are written.
    assert game.teams == [] and game.rosters == []
    details = source.finalize_sync(session_factory=None, connector=None, processed_document_ids=[])[
        "espn"
    ]
    assert details["seasons"] == [
        {
            "season": 2024,
            "teams": 1,
            "rosters": 1,
            "athletes": 1,
            "teams_without_roster": [],
            "games_listed": 3,
            "games_loaded": 1,
            "games_not_final": 1,
            "games_skipped": 1,
        },
        {
            "season": 2027,
            "teams": 1,
            "rosters": 1,
            "athletes": 1,
            "teams_without_roster": [],
            "games_listed": 0,
            "games_loaded": 0,
            "games_not_final": 0,
            "games_skipped": 0,
        },
    ]
    assert details["skipped"] == [
        {"event_id": "2", "reason": "ESPN has no game with this event id"}
    ]
    assert details["tables"] == [{"display_name": "espn_games", "rows": 1}]
    assert details["skipped_rosters"] == []
    assert progress[-1]["message"] == "Fetched 1 of 1 teams"
    assert any(
        p["phase"] == "loading_games" and p["message"] == "Fetched 3 of 3 games" for p in progress
    )


@pytest.mark.asyncio
async def test_fail_mode_stops_at_the_failing_batch_keeping_earlier_ones(monkeypatch):
    monkeypatch.setattr(espn_season_sync, "GAME_BATCH", 1)
    source, writer = _season_source(
        monkeypatch,
        _season_config(incomplete_games="fail"),
        discovered={2024: _discovered(2024, [EVENT, "2", "3"])},
        summaries={
            EVENT: _summary(),
            "2": espn_client.EspnGameError("2", "no plays"),
            "3": _summary(),
        },
    )

    with pytest.raises(EspnGamesUnavailable, match="earlier batches stay written") as caught:
        await _drain(source)

    assert [f.event_id for f in caught.value.failures] == ["2"]
    assert [[g.event_id for g in w["games"]] for w in writer.writes] == [[], [EVENT]]


@pytest.mark.asyncio
async def test_rosters_espn_cannot_give_follow_the_incomplete_games_policy(monkeypatch):
    failure = {"season": "2024", "team_id": "902", "reason": "athlete 5 not found"}
    discovered = {2024: _discovered(2024, [], roster_failures=[failure])}
    source, writer = _season_source(
        monkeypatch,
        _season_config(rosters_table_name="r", incomplete_games="fail"),
        discovered=discovered,
        summaries={},
    )
    with pytest.raises(EspnRostersUnavailable, match="athlete 5 not found"):
        await _drain(source)
    assert writer.writes == []

    source, writer = _season_source(
        monkeypatch,
        _season_config(rosters_table_name="r", incomplete_games="skip"),
        discovered=discovered,
        summaries={},
    )
    await _drain(source)
    details = source.finalize_sync(session_factory=None, connector=None, processed_document_ids=[])[
        "espn"
    ]
    assert details["skipped_rosters"] == [failure]
    assert len(writer.writes) == 1


@pytest.mark.asyncio
async def test_a_season_sync_without_games_fetches_no_game(monkeypatch) -> None:
    source, writer = _season_source(
        monkeypatch,
        _season_config(load_games=False, rosters_table_name="r"),
        discovered={2024: _discovered(2024, [EVENT])},
        summaries={},
    )

    assert await _drain(source) == []
    assert [len(w["games"]) for w in writer.writes] == [0]


@pytest.mark.asyncio
async def test_a_season_sync_needs_the_runtime_bound() -> None:
    source = EspnSource({}, _season_config())
    with pytest.raises(EspnConfigError, match="runtime must be bound"):
        await _drain(source)


@pytest.mark.parametrize(
    "exc",
    [EspnDiscoveryError("x"), EspnRostersUnavailable([{"reason": "x"}])],
)
def test_discovery_failures_are_terminal_config_errors(exc) -> None:
    error = EspnSource.categorize_error(exc)
    assert error.kind == ConnectorErrorKind.CONFIG_INVALID
    assert error.is_terminal
