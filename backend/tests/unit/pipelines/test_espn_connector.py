"""ESPN connector, basketball: parsing, the egress call site, and sync semantics.

Fixtures are small synthetic summaries in ESPN's shape (event 400000001, and
a scheduled game) with the ``header`` and ``plays`` the connector reads. No
test touches the network.
"""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from lodge_egress import EgressError

from backend.core.connectors.runtime.stream_reader_errors import SyncCancelledError
from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.espn import (
    EspnConfigError,
    EspnGamesUnavailable,
    EspnSource,
)
from backend.core.connectors.sources.espn import config as espn_config
from backend.core.connectors.sources.espn import date_sync as espn_date_sync
from backend.core.connectors.sources.espn import seeds as espn_seeds
from backend.core.connectors.sources.espn import source as espn_source
from backend.core.connectors.sources.espn.client import (
    EspnApiError,
    EspnResponseError,
    ScoreboardEvent,
)
from backend.core.connectors.sources.espn.game import (
    GAME_COLUMNS,
    EspnGameError,
    game_row,
)
from backend.core.connectors.sources.espn.leagues import (
    parse_league,
    summary_url,
)
from backend.core.connectors.sources.espn.plays import play_columns
from backend.core.connectors.sources.espn.source import LoadedGame

pytestmark = pytest.mark.unit

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "espn"
EVENT = "400000001"
MEN = parse_league("basketball/mens-college-basketball")
WOMEN = parse_league("basketball/womens-college-basketball")
PLAY_COLUMNS = play_columns(MEN)
# A women's game: four 10-minute quarters.
WOMENS_EVENT = "400000003"
VIDEO = "a0000126-0000-4000-9000-000000000126"


def _summary(event_id: str = EVENT) -> dict[str, Any]:
    return json.loads((_FIXTURES / f"summary_{event_id}.json").read_text())


def _womens_summary() -> dict[str, Any]:
    return _summary(WOMENS_EVENT)


def _scheduled() -> dict[str, Any]:
    return json.loads((_FIXTURES / "summary_scheduled.json").read_text())


def _result(
    status: int,
    payload: Any = None,
    *,
    truncated: bool = False,
    headers: dict[str, str] | None = None,
) -> SimpleNamespace:
    body = b"" if payload is None else json.dumps(payload).encode()
    return SimpleNamespace(
        status=status, body=body, headers=headers or {}, truncated=truncated, url=""
    )


def test_sync_names_every_table_it_writes() -> None:
    assert EspnSource.predict_table_names({"seed_items": [EVENT]}) == [
        "espn_plays",
        "espn_games",
    ]
    assert EspnSource.predict_table_names(
        {
            "include_plays": False,
            "teams_table_name": "teams",
            "player_stats_table_name": "stats",
            "win_probability_table_name": "wp",
        }
    ) == ["espn_games", "teams", "stats", "wp"]
    assert EspnSource.predict_table_names(
        {"output_table_name": " plays ", "games_table_name": " games "}
    ) == ["plays", "games"]


def test_registered_with_a_valid_spec() -> None:
    assert SourceRegistry.get("espn") is EspnSource
    spec = EspnSource.spec()
    assert spec.connector_type == "espn"
    assert set(spec.config_schema["properties"]) >= {
        "seed_mode",
        "seed_items",
        "seed_datatable_id",
        "seed_column",
        "start_date",
        "end_date",
        "player_stats_table_name",
        "win_probability_table_name",
    }


# -- config and sync semantics -------------------------------------------


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({"seed_mode": "list", "seed_items": []}, "at least one event id"),
        ({"seed_mode": "list", "seed_items": "400000001"}, "must be a list"),
        ({"seed_mode": "list", "seed_items": ["40000000O"]}, "not an ESPN event id"),
        ({"seed_mode": "datatable", "seed_column": "espn_id"}, "seed_datatable_id"),
        ({"seed_mode": "datatable", "seed_datatable_id": str(uuid.uuid4())}, "seed_column"),
        ({"seed_mode": "api"}, "seed_mode"),
        ({"league": "nba", "seed_items": [EVENT]}, "sport/league"),
        ({"league": "curling/olympics", "seed_items": [EVENT]}, "sport must be one of"),
        ({"league": "basketball/NBA?x=1", "seed_items": [EVENT]}, "not an ESPN league slug"),
        ({"league": ["basketball/nba"], "seed_items": [EVENT]}, "sport/league"),
        ({"league": "soccer/eng.1", "seed_items": [EVENT]}, "no play-by-play for soccer"),
        ({"seed_items": [EVENT], "incomplete_games": "ignore"}, "incomplete_games"),
        ({"seed_items": [EVENT], "include_plays": "yes"}, "include_plays"),
        ({"seed_items": [EVENT], "scoreboard_group": "50&x=1"}, "scoreboard_group"),
        ({"seed_items": [EVENT], "player_stats_table_name": "espn_games"}, "distinct"),
        ({"seed_mode": "dates", "start_date": "2026-11-03"}, "end_date"),
        (
            {"seed_mode": "dates", "start_date": "11/03/2026", "end_date": "2026-11-04"},
            "start_date must be a date",
        ),
        (
            {"seed_mode": "dates", "start_date": "2026-11-04", "end_date": "2026-11-03"},
            "not be before",
        ),
        (
            {"seed_mode": "dates", "start_date": "2025-11-01", "end_date": "2026-11-03"},
            "more than 366 days",
        ),
        (
            {
                "seed_mode": "dates",
                "start_date": "2026-11-03",
                "end_date": "2026-11-03",
                "video_id": VIDEO,
            },
            "exactly one game",
        ),
        ({"seed_items": [EVENT], "video_id": "clip-7"}, "must be a video id"),
        ({"seed_items": [EVENT, "400000002"], "video_id": VIDEO}, "exactly one game"),
        (
            {
                "seed_mode": "datatable",
                "seed_datatable_id": str(uuid.uuid4()),
                "seed_column": "espn_id",
                "video_id": VIDEO,
            },
            "exactly one game",
        ),
    ],
)
def test_invalid_config_is_refused(config: dict[str, Any], message: str) -> None:
    with pytest.raises(EspnConfigError, match=message):
        EspnSource({}, config)


def test_too_many_events_is_refused_not_read_in_part(monkeypatch) -> None:
    monkeypatch.setattr(espn_config, "MAX_EVENTS_PER_SYNC", 2)
    with pytest.raises(EspnConfigError, match="more than 2 games"):
        EspnSource({}, {"seed_mode": "list", "seed_items": ["1", "2", "3"]})


def test_league_defaults_to_mens_college_basketball() -> None:
    assert EspnSource({}, {"seed_items": [EVENT]}).settings.league == MEN
    assert EspnSource({}, {"league": None, "seed_items": [EVENT]}).settings.league == MEN
    womens = EspnSource(
        {}, {"league": " basketball/womens-college-basketball ", "seed_items": [EVENT]}
    )
    assert womens.settings.league == WOMEN
    spec = EspnSource.spec().config_schema["properties"]["league"]
    assert spec["default"] == MEN.path and WOMEN.path in spec["description"]
    pattern = re.compile(spec["pattern"])
    assert pattern.match(MEN.path) and pattern.match("soccer/eng.1")
    assert not pattern.match("cricket/ipl") and not pattern.match("nba")
    assert "league" in EspnSource.SCOPE_FIELDS


@pytest.mark.asyncio
async def test_listed_ids_are_deduplicated_in_order() -> None:
    source = EspnSource({}, {"seed_items": ["2", 1, "2", " 1 "]})
    assert (await source.resolve_seed()).event_ids == ["2", "1"]


async def _drain(source: EspnSource) -> list[dict[str, Any]]:
    (stream,) = source.streams()
    return [record.data async for record in stream.read_records(SyncMode.FULL_REFRESH)]


@pytest.mark.asyncio
async def test_the_one_games_video_lands_on_its_game_row(monkeypatch) -> None:
    monkeypatch.setattr(
        espn_source,
        "fetch_summary",
        lambda event_id, league: (summary_url(event_id, league), _summary()),
    )
    source = EspnSource({}, {"seed_items": [EVENT], "video_id": VIDEO.upper()})

    records = await _drain(source)

    (game,) = source._games
    assert game.row["video_id"] == VIDEO
    assert tuple(game.row) == GAME_COLUMNS
    assert all("video_id" not in record for record in records)


@pytest.mark.asyncio
async def test_sync_reads_every_game_before_accepting_any(monkeypatch) -> None:
    second = _summary()
    second["header"]["competitions"][0]["status"]["type"]["completed"] = False
    payloads = {EVENT: _summary(), "400000002": second}
    monkeypatch.setattr(
        espn_source,
        "fetch_summary",
        lambda event_id, league: (summary_url(event_id, league), payloads[event_id]),
    )
    source = EspnSource({}, {"seed_items": [EVENT, "400000002", "1"]})
    payloads["1"] = _scheduled()

    with pytest.raises(EspnGamesUnavailable) as caught:
        await _drain(source)

    assert [failure.event_id for failure in caught.value.failures] == ["400000002", "1"]
    assert "nothing was written" in str(caught.value)
    # The good game was fetched but nothing reaches finalize_sync.
    assert source._games == []
    details = source.finalize_sync(session_factory=None, connector=None, processed_document_ids=[])
    assert details == {
        "espn": {"tables": [], "games": [], "rosters": [], "skipped": [], "not_final": []}
    }


@pytest.mark.asyncio
async def test_sync_yields_every_play_and_reports_progress(monkeypatch) -> None:
    monkeypatch.setattr(
        espn_source,
        "fetch_summary",
        lambda event_id, league: (summary_url(event_id, league), _summary()),
    )
    progress: list[dict[str, Any]] = []
    source = EspnSource({}, {"seed_items": [EVENT]})
    source.set_progress_reporter(progress.append)

    records = await _drain(source)

    assert len(records) == 40
    assert [(game.event_id, game.url, len(game.plays)) for game in source._games] == [
        (EVENT, summary_url(EVENT, MEN), 40)
    ]
    assert source._games[0].row == game_row(EVENT, _summary(), MEN)
    assert progress[-1]["message"] == "Fetched 1 of 1 games"


@pytest.mark.asyncio
async def test_womens_connector_fetches_and_records_the_womens_league(monkeypatch) -> None:
    requested: list[tuple[str, str]] = []

    def fetch(event_id: str, league) -> tuple[str, dict[str, Any]]:
        requested.append((event_id, league))
        return summary_url(event_id, league), _womens_summary()

    monkeypatch.setattr(espn_source, "fetch_summary", fetch)
    source = EspnSource({}, {"league": WOMEN.path, "seed_items": [WOMENS_EVENT]})

    records = await _drain(source)

    assert requested == [(WOMENS_EVENT, WOMEN)]
    assert len(records) == 48 and {record["league"] for record in records} == {WOMEN.slug}
    assert source._games[0].url == summary_url(WOMENS_EVENT, WOMEN)
    assert source._games[0].row["league"] == WOMEN.slug


@pytest.mark.asyncio
async def test_cancel_stops_before_the_next_fetch(monkeypatch) -> None:
    fetched: list[str] = []
    monkeypatch.setattr(
        espn_source,
        "fetch_summary",
        lambda event_id, league: (
            fetched.append(event_id) or (summary_url(event_id, league), _summary())
        ),
    )
    source = EspnSource({}, {"seed_items": [EVENT, "400000002"]})
    source.set_cancel_checker(lambda: len(fetched) >= 1)

    with pytest.raises(SyncCancelledError):
        await _drain(source)
    assert fetched == [EVENT]


@pytest.mark.asyncio
async def test_datatable_mode_requires_the_runtime_binding() -> None:
    source = EspnSource(
        {},
        {"seed_mode": "datatable", "seed_datatable_id": str(uuid.uuid4()), "seed_column": "id"},
    )
    with pytest.raises(EspnConfigError, match="runtime bound"):
        await source.resolve_seed()


@pytest.mark.parametrize(
    ("exc", "kind", "terminal"),
    [
        (
            EspnGamesUnavailable([EspnGameError(EVENT, "the game is not final")]),
            "config_invalid",
            True,
        ),
        (EspnConfigError("bad"), "config_invalid", True),
        (EgressError("not authorized: evil.example"), "config_invalid", True),
        (EspnResponseError("scoreboard lists no events"), "config_invalid", True),
        (EspnApiError(429, "u"), "rate_limited", False),
        (EspnApiError(503, "u"), "upstream_5xx", False),
        (EspnApiError(403, "u"), "rate_limited", False),
        (httpx.ConnectError("down"), "network", False),
    ],
)
def test_errors_are_classified(exc: BaseException, kind: str, terminal: bool) -> None:
    error = EspnSource.categorize_error(exc)
    assert error.kind == ConnectorErrorKind(kind)
    assert error.is_terminal is terminal


def test_check_connection_reports_failure_without_raising(monkeypatch) -> None:
    def refuse(league) -> None:
        raise EspnApiError(503, "https://site.api.espn.com/scoreboard")

    monkeypatch.setattr(espn_source, "check_reachable", refuse)
    source = EspnSource({}, {"seed_items": [EVENT]})
    ok, reason = source.check_connection()
    assert ok is False and "HTTP 503" in str(reason)
    checked: list[str] = []
    monkeypatch.setattr(espn_source, "check_reachable", checked.append)
    assert source.check_connection() == (True, None)
    EspnSource({}, {"league": WOMEN.path, "seed_items": [EVENT]}).check_connection()
    assert checked == [MEN, WOMEN]


# -- scoreboard days, skipped games, optional tables ------------------------------


def _dates(**over: Any) -> dict[str, Any]:
    return {"seed_mode": "dates", "start_date": "2026-11-03", "end_date": "2026-11-05", **over}


def _scoreboards(monkeypatch, days: dict[str, list[ScoreboardEvent]]) -> list[tuple]:
    asked: list[tuple] = []

    def fetch(league, day, group):
        asked.append((league.path, day.isoformat(), group))
        return days.get(day.isoformat(), [])

    monkeypatch.setattr(espn_seeds, "fetch_scoreboard", fetch)
    return asked


@pytest.mark.asyncio
async def test_date_range_loads_each_days_final_games_and_reports_the_rest(monkeypatch) -> None:
    asked = _scoreboards(
        monkeypatch,
        {
            "2026-11-03": [
                ScoreboardEvent("1", True, "Final"),
                ScoreboardEvent("2", False, "Postponed"),
            ],
            # A game ESPN lists on two days counts once; final wins over not final.
            "2026-11-04": [
                ScoreboardEvent("1", True, "Final"),
                ScoreboardEvent("3", False, "Canceled"),
            ],
            "2026-11-05": [ScoreboardEvent("3", True, "Final")],
        },
    )
    progress: list[dict[str, Any]] = []
    source = EspnSource({}, _dates())
    source.set_progress_reporter(progress.append)

    seed = await source.resolve_seed()

    assert seed.event_ids == ["1", "3"]
    assert seed.not_final == [{"event_id": "2", "status": "Postponed"}]
    # College basketball lists every Division I game, not only ranked ones.
    assert asked == [(MEN.path, day, "50") for day in ("2026-11-03", "2026-11-04", "2026-11-05")]
    assert progress[-1]["message"] == "Fetched 3 of 3 days"


@pytest.mark.asyncio
async def test_scoreboard_group_can_be_set_and_pro_leagues_send_none(monkeypatch) -> None:
    asked = _scoreboards(monkeypatch, {})
    await EspnSource(
        {}, _dates(league="football/college-football", scoreboard_group="81")
    ).resolve_seed()
    await EspnSource({}, _dates(league="basketball/nba", end_date="2026-11-03")).resolve_seed()
    assert asked[0] == ("football/college-football", "2026-11-03", "81")
    assert asked[-1] == ("basketball/nba", "2026-11-03", None)


class _Writer:
    """Records each write in place of the table writer."""

    def __init__(self) -> None:
        self.batches: list[list[str]] = []

    def write(self, *, games, rosters) -> None:
        del rosters
        self.batches.append([game.event_id for game in games])

    def tables(self) -> list[dict[str, Any]]:
        return [{"rows": sum(map(len, self.batches))}]


def _long_range(monkeypatch, count: int, **over: Any) -> tuple[EspnSource, _Writer]:
    """A date range holding more games than one sync keeps in memory."""

    monkeypatch.setattr(espn_source, "MAX_EVENTS_PER_SYNC", 2)
    monkeypatch.setattr(espn_date_sync, "GAME_BATCH", 2)
    _scoreboards(
        monkeypatch,
        {"2026-11-03": [ScoreboardEvent(str(n), True, "Final") for n in range(1, count + 1)]},
    )
    source, writer = EspnSource({}, _dates(**over)), _Writer()
    monkeypatch.setattr(source, "_writer", lambda: writer)

    def fetch_game(event_id: str) -> LoadedGame:
        if event_id == "3":
            raise EspnGameError(event_id, "no play-by-play")
        return LoadedGame(event_id=event_id, url="", row={}, plays=[{"game_id": event_id}])

    monkeypatch.setattr(source, "fetch_game", fetch_game)
    return source, writer


@pytest.mark.asyncio
async def test_a_long_date_range_is_written_in_batches_into_the_same_tables(monkeypatch) -> None:
    source, writer = _long_range(monkeypatch, 5, incomplete_games="skip")

    rows = await _drain(source)

    assert writer.batches == [["1", "2"], ["4"], ["5"]]
    assert len(rows) == 4
    details = source.finalize_sync(session_factory=None, connector=None, processed_document_ids=[])
    assert details["espn"]["games_loaded"] == 4
    assert details["espn"]["skipped"] == [{"event_id": "3", "reason": "no play-by-play"}]
    assert details["espn"]["tables"] == [{"rows": 4}]


@pytest.mark.asyncio
async def test_a_long_date_range_told_to_fail_keeps_the_batches_before(monkeypatch) -> None:
    source, writer = _long_range(monkeypatch, 5, incomplete_games="fail")
    with pytest.raises(EspnGamesUnavailable, match="earlier batches stay written.*'skip'"):
        await _drain(source)
    assert writer.batches == [["1", "2"]]


@pytest.mark.asyncio
async def test_date_range_with_no_final_games_writes_nothing_and_says_why(monkeypatch) -> None:
    _scoreboards(monkeypatch, {"2026-11-04": [ScoreboardEvent("9", False, "Postponed")]})
    fetched: list[str] = []
    monkeypatch.setattr(espn_source, "fetch_summary", lambda e, lg: fetched.append(e))
    source = EspnSource({}, _dates())

    assert await _drain(source) == []

    assert fetched == []
    details = source.finalize_sync(session_factory=None, connector=None, processed_document_ids=[])
    assert details["espn"]["tables"] == []
    assert details["espn"]["not_final"] == [{"event_id": "9", "status": "Postponed"}]


@pytest.mark.asyncio
async def test_cancel_stops_the_scoreboard_walk(monkeypatch) -> None:
    asked = _scoreboards(monkeypatch, {})
    source = EspnSource({}, _dates())
    source.set_cancel_checker(lambda: len(asked) >= 1)
    with pytest.raises(SyncCancelledError):
        await source.resolve_seed()
    assert len(asked) == 1


@pytest.mark.asyncio
async def test_skip_mode_loads_the_complete_games_and_lists_each_skipped_one(monkeypatch) -> None:
    payloads = {EVENT: _summary(), "1": _scheduled()}
    monkeypatch.setattr(
        espn_source,
        "fetch_summary",
        lambda event_id, league: (summary_url(event_id, league), payloads[event_id]),
    )
    source = EspnSource({}, {"seed_items": [EVENT, "1"], "incomplete_games": "skip"})

    records = await _drain(source)

    assert len(records) == 40
    assert [game.event_id for game in source._games] == [EVENT]
    assert source._skipped == [{"event_id": "1", "reason": "the game is not final (11/10 - TBD)"}]


@pytest.mark.asyncio
async def test_skip_mode_still_fails_when_every_game_is_incomplete(monkeypatch) -> None:
    monkeypatch.setattr(
        espn_source,
        "fetch_summary",
        lambda event_id, league: (summary_url(event_id, league), _scheduled()),
    )
    source = EspnSource({}, {"seed_items": ["1", "2"], "incomplete_games": "skip"})
    with pytest.raises(EspnGamesUnavailable, match="2 game\\(s\\) could not be loaded"):
        await _drain(source)


@pytest.mark.asyncio
async def test_a_requested_table_espn_lacks_makes_the_game_incomplete(monkeypatch) -> None:
    # The college fixture carries plays only: no box score, no win probability.
    monkeypatch.setattr(
        espn_source,
        "fetch_summary",
        lambda event_id, league: (summary_url(event_id, league), _summary()),
    )
    source = EspnSource({}, {"seed_items": [EVENT], "win_probability_table_name": "wp"})
    with pytest.raises(EspnGamesUnavailable, match="no win probability"):
        await _drain(source)


@pytest.mark.asyncio
async def test_plays_can_be_left_out(monkeypatch) -> None:
    monkeypatch.setattr(
        espn_source,
        "fetch_summary",
        lambda event_id, league: (summary_url(event_id, league), _summary()),
    )
    source = EspnSource({}, {"seed_items": [EVENT], "include_plays": False})

    assert await _drain(source) == []
    (game,) = source._games
    assert game.plays == [] and game.row["espn_event_id"] == EVENT
