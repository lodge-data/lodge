"""ESPN connector through the real governed table storage path.

Only the ESPN request is substituted (with a synthetic summary); config
parsing, the seed-table read, the table commit, transactions, reads,
and lineage execute the actual code against Postgres.
"""

from __future__ import annotations

import json
import uuid
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.espn import EspnConfigError, EspnSource
from backend.core.connectors.sources.espn import date_sync as espn_date_sync
from backend.core.connectors.sources.espn import seeds as espn_seeds
from backend.core.connectors.sources.espn import source as espn_source
from backend.core.connectors.sources.espn.client import ScoreboardEvent
from backend.core.connectors.sources.espn.leagues import parse_league, summary_url
from backend.core.connectors.sources.espn.plays import play_key_columns, plays_rows
from backend.core.connectors.sources.tabular_sync import commit_tabular_table
from backend.core.tables.duckdb.single import read_datatable_rows
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.assets.edges import AssetEdge
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction
from backend.tests.support.iceberg_warehouse import warehouse  # noqa: F401

pytestmark = pytest.mark.integration

EVENT = "400000001"
WOMENS_EVENT = "400000003"
_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "espn"
MEN = parse_league("basketball/mens-college-basketball")
WOMEN = parse_league("basketball/womens-college-basketball")
PLAYS_PATH = "espn:plays:basketball"
GAMES_PATH = "espn:games"


def _summary(event_id: str) -> dict[str, Any]:
    return json.loads((_FIXTURES / f"summary_{event_id}.json").read_text())


@pytest.fixture
def espn_storage(db_session, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    connection = db_session.connection()
    monkeypatch.setattr(
        "backend.core.db.session._session_factory",
        lambda: Session(bind=connection, join_transaction_mode="create_savepoint"),
    )
    for name in ("resource_operation", "storage_capacity", "storage_release"):
        monkeypatch.setattr(
            f"backend.core.tables.iceberg.metered_fileio.{name}",
            lambda **kw: nullcontext(),
        )
    fetched: list[str] = []

    def fetch(event_id: str, league) -> tuple[str, dict[str, Any]]:
        fetched.append(event_id)
        return summary_url(event_id, league), _summary(event_id)

    monkeypatch.setattr(espn_source, "fetch_summary", fetch)
    return fetched


async def _sync(source: EspnSource, session_factory, connector, job_id: str):
    source.bind_runtime(session_factory=session_factory, connector=connector)
    source.bind_sync_job(job_id)
    for stream in source.streams():
        _ = [record async for record in stream.read_records(SyncMode.FULL_REFRESH)]
    return source.finalize_sync(
        session_factory=session_factory, connector=connector, processed_document_ids=[]
    )


def _connector_table(db_session, connector, source_path: str) -> DataTable:
    db_session.expire_all()
    return db_session.scalars(
        select(DataTable).where(
            DataTable.connector_config_id == connector.id,
            DataTable.source_path == source_path,
        )
    ).one()


def _plays_table(db_session, connector) -> DataTable:
    return _connector_table(db_session, connector, PLAYS_PATH)


def _espn_games_table(db_session, connector) -> DataTable:
    return _connector_table(db_session, connector, GAMES_PATH)


def _transactions(db_session, table: DataTable) -> list[DataTableTransaction]:
    return list(
        db_session.scalars(
            select(DataTableTransaction).where(DataTableTransaction.datatable_id == table.id)
        )
    )


@pytest.mark.asyncio
async def test_event_id_becomes_plays_table_with_text_ids_and_event_lineage(
    db_session, session_factory, connector, espn_storage
):
    connector.connector_type = "espn"
    db_session.add(connector)
    db_session.commit()
    config = {"seed_mode": "list", "seed_items": [EVENT], "output_table_name": "scratch_plays"}

    details = await _sync(EspnSource({}, config), session_factory, connector, "job-1")

    table = _plays_table(db_session, connector)
    assert table.display_name == "scratch_plays"
    assert table.project_id == connector.project_id
    assert table.tenant_id == connector.tenant_id
    assert table.pk_columns == ["game_id", "sequence"]
    assert details["espn"]["tables"][0]["id"] == str(table.id)
    # The plays table comes first: a model step reads the first table as its context.
    games_table = _espn_games_table(db_session, connector)
    assert details["espn"]["tables"][1]["id"] == str(games_table.id)
    assert games_table.display_name == "espn_games"
    assert games_table.pk_columns == ["espn_event_id"]
    assert read_datatable_rows(db_session, games_table).rows == [
        {
            "espn_event_id": EVENT,
            "game_name": "Northfield Otters at Lakemont Herons",
            "game_date": "2024-03-22",
            "start_time": "2024-03-23T01:50:00+00:00",
            "sport": "basketball",
            "league": MEN.slug,
            "season": 2024,
            "season_type": "postseason",
            "venue": None,
            "home_team_id": "902",
            "home_team": "Lakemont Herons",
            "away_team_id": "901",
            "away_team": "Northfield Otters",
            "home_score": 17,
            "away_score": 16,
            "video_id": None,
        }
    ]
    assert details["espn"]["games"] == [
        {
            "event_id": EVENT,
            "source_url": summary_url(EVENT, MEN),
            "plays": 40,
            "player_stats": 0,
            "win_probability": 0,
        }
    ]
    columns = {column["name"]: column["type"] for column in table.columns}
    for id_column in ("game_id", "play_id", "team_id", "home_team_id", "away_team_id"):
        assert columns[id_column] == "TEXT", columns
    rows = read_datatable_rows(db_session, table).rows
    assert len(rows) == 40
    jump = next(row for row in rows if row["sequence"] == 101799901)
    assert jump["game_id"] == EVENT and jump["team_id"] == "902"
    assert jump["team_name"] == "Lakemont Herons"
    assert jump["feed_index"] == 0

    edges = list(
        db_session.scalars(
            select(AssetEdge).where(
                AssetEdge.upstream_id == connector.id,
                AssetEdge.downstream_id == table.id,
            )
        )
    )
    per_event = [edge for edge in edges if edge.locator]
    assert len(per_event) == 1
    assert per_event[0].locator == {"stream": "plays", "record_id": EVENT}
    game_edges = [
        edge
        for edge in db_session.scalars(
            select(AssetEdge).where(
                AssetEdge.upstream_id == connector.id,
                AssetEdge.downstream_id == games_table.id,
            )
        )
        if edge.locator
    ]
    assert [edge.locator for edge in game_edges] == [{"stream": "games", "record_id": EVENT}]
    assert game_edges[0].downstream_locator == {"identity": {"espn_event_id": EVENT}}
    assert per_event[0].downstream_locator == {"identity": {"game_id": EVENT}}
    assert per_event[0].edge_metadata["source_url"] == summary_url(EVENT, MEN)

    # A later sync of the same game is a new transaction, not new rows;
    # a worker retry of the same job is a no-op.
    transactions = len(_transactions(db_session, table))
    for job_id in ("job-2", "job-3"):
        await _sync(EspnSource({}, config), session_factory, connector, job_id)
        table = _plays_table(db_session, connector)
        transactions += 1
        assert len(_transactions(db_session, table)) == transactions, job_id
        assert len(read_datatable_rows(db_session, table).rows) == 40
    await _sync(EspnSource({}, config), session_factory, connector, "job-3")
    assert len(_transactions(db_session, _plays_table(db_session, connector))) == transactions
    edges_after = db_session.scalars(
        select(AssetEdge).where(
            AssetEdge.upstream_id == connector.id, AssetEdge.downstream_id == table.id
        )
    ).all()
    assert len(edges_after) == len(edges)


def _games_table(db_session, project_id: uuid.UUID, event_ids: list[Any]) -> DataTable:
    table = create_table_from_dataframe(
        session=db_session,
        project_id=project_id,
        display_name=f"games {uuid.uuid4().hex[:6]}",
        df=pd.DataFrame({"espn_event_id": event_ids, "opponent": ["x"] * len(event_ids)}),
    )
    db_session.commit()
    return table


@pytest.mark.asyncio
async def test_event_ids_read_from_a_project_table_column(
    db_session, session_factory, connector, espn_storage
):
    connector.connector_type = "espn"
    db_session.add(connector)
    db_session.commit()
    # A hand-loaded games table holds the ids as integers, with a gap.
    games = _games_table(db_session, connector.project_id, [400000001, None, 400000001])
    config = {
        "seed_mode": "datatable",
        "seed_datatable_id": str(games.id),
        "seed_column": "espn_event_id",
    }

    await _sync(EspnSource({}, config), session_factory, connector, "job-seed")

    assert espn_storage == [EVENT]
    assert len(read_datatable_rows(db_session, _plays_table(db_session, connector)).rows) == 40


@pytest.mark.asyncio
async def test_seed_table_from_another_project_is_refused(
    db_session, session_factory, connector, espn_storage, admin_user
):
    other = Project(
        id=uuid.uuid4(),
        tenant_id=connector.tenant_id,
        name="Other",
        owner_id=admin_user.id,
    )
    db_session.add(other)
    db_session.commit()
    foreign = _games_table(db_session, other.id, [400000001])
    source = EspnSource(
        {},
        {
            "seed_mode": "datatable",
            "seed_datatable_id": str(foreign.id),
            "seed_column": "espn_event_id",
        },
    )

    with pytest.raises(EspnConfigError, match="not a live table in this project"):
        await _sync(source, session_factory, connector, "job-x")
    assert espn_storage == []


@pytest.mark.asyncio
async def test_missing_seed_column_is_named(db_session, session_factory, connector, espn_storage):
    games = _games_table(db_session, connector.project_id, [400000001])
    source = EspnSource(
        {},
        {"seed_mode": "datatable", "seed_datatable_id": str(games.id), "seed_column": "event"},
    )
    with pytest.raises(EspnConfigError, match="has no column 'event'"):
        await _sync(source, session_factory, connector, "job-y")


@pytest.mark.asyncio
async def test_womens_games_land_with_their_league(
    db_session, session_factory, connector, espn_storage
):
    connector.connector_type = "espn"
    db_session.add(connector)
    db_session.commit()
    config = {"league": WOMEN.path, "seed_mode": "list", "seed_items": [WOMENS_EVENT]}

    details = await _sync(EspnSource({}, config), session_factory, connector, "job-w")

    table = _plays_table(db_session, connector)
    assert details["espn"]["games"] == [
        {
            "event_id": WOMENS_EVENT,
            "source_url": summary_url(WOMENS_EVENT, WOMEN),
            "plays": 48,
            "player_stats": 0,
            "win_probability": 0,
        }
    ]
    assert {column["name"]: column["type"] for column in table.columns}["league"] == "TEXT"
    rows = read_datatable_rows(db_session, table).rows
    assert len(rows) == 48
    assert {row["league"] for row in rows} == {WOMEN.slug}
    assert {row["period"] for row in rows} == {1, 2, 3, 4}


@pytest.mark.parametrize("storage_format", ["native", "iceberg"])
@pytest.mark.asyncio
async def test_plays_table_from_before_new_columns_gains_them_on_the_next_sync(
    request, db_session, session_factory, connector, espn_storage, monkeypatch, storage_format
):
    """Tables written before rows carried ``league`` and ``play_id`` upgrade in place.

    This is the shape an ``espn_basketball`` plays table has when migration 0842
    moves it to this connector. Every play of the game is rewritten by the
    sync, so no row is left without the new columns.
    """

    if storage_format == "iceberg":
        request.getfixturevalue("warehouse")
    monkeypatch.setattr(settings, "new_table_storage_format", storage_format)
    connector.connector_type = "espn"
    db_session.add(connector)
    db_session.commit()
    legacy_rows = [
        {key: value for key, value in row.items() if key not in ("league", "play_id")}
        for row in plays_rows(EVENT, _summary(EVENT), MEN)
    ]
    commit_tabular_table(
        session_factory=session_factory,
        connector=connector,
        rows=legacy_rows,
        display_name="espn_plays",
        source_path=PLAYS_PATH,
        key_columns=list(play_key_columns(MEN)),
    )
    legacy = _plays_table(db_session, connector)
    assert legacy.storage_format == storage_format
    assert not {"league", "play_id"} & {column["name"] for column in legacy.columns}

    config = {"seed_mode": "list", "seed_items": [EVENT]}
    await _sync(EspnSource({}, config), session_factory, connector, "job-upgrade")

    table = _plays_table(db_session, connector)
    assert table.id == legacy.id
    assert {"league", "play_id"} <= {column["name"] for column in table.columns}
    rows = read_datatable_rows(db_session, table).rows
    assert len(rows) == 40
    assert {row["league"] for row in rows} == {MEN.slug}
    assert all(row["play_id"] for row in rows)


@pytest.mark.asyncio
async def test_optional_teams_table_upserts_new_teams_and_keeps_game_lineage(
    db_session, session_factory, connector, espn_storage, monkeypatch
):
    connector.connector_type = "espn"
    db_session.add(connector)
    db_session.commit()
    next_event = "400000002"
    second = _summary(EVENT)
    away = next(
        c for c in second["header"]["competitions"][0]["competitors"] if c["homeAway"] == "away"
    )
    old_id = str(away["id"])
    away["id"] = "999999"
    away["team"].update(id="999999", displayName="Example University", abbreviation="EXU")
    for play in second["plays"]:
        if str((play.get("team") or {}).get("id")) == old_id:
            play["team"]["id"] = "999999"

    def fetch(event_id: str, league):
        return summary_url(event_id, league), _summary(EVENT) if event_id == EVENT else second

    monkeypatch.setattr(espn_source, "fetch_summary", fetch)
    config = {"seed_mode": "list", "seed_items": [EVENT], "teams_table_name": "espn_teams"}
    details = await _sync(EspnSource({}, config), session_factory, connector, "teams-1")
    table = _connector_table(db_session, connector, f"espn:teams:{MEN.path}")
    assert details["espn"]["tables"][-1]["id"] == str(table.id)
    first = read_datatable_rows(db_session, table).rows
    assert {row["espn_team_id"] for row in first} == {"902", "901"}
    assert all(row["league"] == MEN.slug for row in first)
    assert next(row for row in first if row["espn_team_id"] == "902")["name"] == "Lakemont Herons"

    config["seed_items"] = [next_event]
    await _sync(EspnSource({}, config), session_factory, connector, "teams-2")
    table = _connector_table(db_session, connector, f"espn:teams:{MEN.path}")
    rows = read_datatable_rows(db_session, table).rows
    assert len(rows) == 3
    assert {row["espn_team_id"] for row in rows} == {"902", "901", "999999"}
    example = next(row for row in rows if row["espn_team_id"] == "999999")
    assert example["name"] == "Example University"
    await _sync(EspnSource({}, config), session_factory, connector, "teams-2")
    assert (
        len(
            read_datatable_rows(
                db_session, _connector_table(db_session, connector, f"espn:teams:{MEN.path}")
            ).rows
        )
        == 3
    )

    edges = list(
        db_session.scalars(
            select(AssetEdge).where(
                AssetEdge.upstream_id == connector.id,
                AssetEdge.downstream_id == table.id,
            )
        )
    )
    scoped = [edge for edge in edges if edge.locator and edge.locator.get("stream") == "teams"]
    assert len(scoped) == 4
    assert {edge.downstream_locator["identity"]["espn_team_id"] for edge in scoped} == {
        "902",
        "901",
        "999999",
    }
    assert all(edge.downstream_locator["identity"]["league"] == MEN.slug for edge in scoped)

    # The same connector can serve separate leagues without mixing mappings.
    monkeypatch.setattr(
        espn_source,
        "fetch_summary",
        lambda event, league: (summary_url(event, league), _summary(event)),
    )
    config.update(league=WOMEN.path, seed_items=[WOMENS_EVENT])
    await _sync(EspnSource({}, config), session_factory, connector, "teams-women")
    womens = _connector_table(db_session, connector, f"espn:teams:{WOMEN.path}")
    assert womens.id != table.id
    assert {row["league"] for row in read_datatable_rows(db_session, womens).rows} == {WOMEN.slug}


@pytest.mark.asyncio
async def test_nba_game_writes_every_requested_table_with_per_game_lineage(
    db_session, session_factory, connector, monkeypatch, espn_storage
):
    connector.connector_type = "espn"
    db_session.add(connector)
    db_session.commit()
    nba, event = parse_league("basketball/nba"), "400000008"
    payload = json.loads((_FIXTURES / f"summary_nba_{event}.json").read_text())
    monkeypatch.setattr(
        espn_source,
        "fetch_summary",
        lambda event_id, league: (summary_url(event_id, league), payload),
    )
    config = {
        "league": nba.path,
        "seed_items": [event],
        "teams_table_name": "nba_teams",
        "player_stats_table_name": "nba_player_stats",
        "win_probability_table_name": "nba_win_probability",
    }

    details = await _sync(EspnSource({}, config), session_factory, connector, "nba-1")

    names = [table["display_name"] for table in details["espn"]["tables"]]
    assert names == [
        "espn_plays",
        "espn_games",
        "nba_teams",
        "nba_player_stats",
        "nba_win_probability",
    ]
    assert details["espn"]["games"] == [
        {
            "event_id": event,
            "source_url": summary_url(event, nba),
            "plays": 40,
            "player_stats": 56,
            "win_probability": 40,
        }
    ]
    stats = _connector_table(db_session, connector, "espn:player_stats")
    assert stats.pk_columns == ["game_id", "athlete_id", "stat_group", "stat"]
    stat_rows = read_datatable_rows(db_session, stats).rows
    assert len(stat_rows) == 56
    minutes = next(
        row
        for row in stat_rows
        if row["athlete_name"] == "Calix Larkmoor" and row["stat"] == "minutes"
    )
    assert (minutes["value_text"], minutes["value_number"]) == ("7", 7.0)
    win = _connector_table(db_session, connector, "espn:win_probability")
    assert win.pk_columns == ["game_id", "play_id"]
    assert len(read_datatable_rows(db_session, win).rows) == 40
    for table in (stats, win):
        edges = [
            edge
            for edge in db_session.scalars(
                select(AssetEdge).where(
                    AssetEdge.upstream_id == connector.id,
                    AssetEdge.downstream_id == table.id,
                )
            )
            if edge.locator
        ]
        assert [edge.downstream_locator for edge in edges] == [{"identity": {"game_id": event}}]


@pytest.mark.asyncio
async def test_skipped_games_are_listed_and_the_rest_are_written(
    db_session, session_factory, connector, monkeypatch, espn_storage
):
    connector.connector_type = "espn"
    db_session.add(connector)
    db_session.commit()
    scheduled = json.loads((_FIXTURES / "summary_scheduled.json").read_text())
    monkeypatch.setattr(
        espn_source,
        "fetch_summary",
        lambda event_id, league: (
            summary_url(event_id, league),
            _summary(EVENT) if event_id == EVENT else scheduled,
        ),
    )
    config = {"seed_items": [EVENT, "400000004"], "incomplete_games": "skip"}

    details = await _sync(EspnSource({}, config), session_factory, connector, "skip-1")

    assert [game["event_id"] for game in details["espn"]["games"]] == [EVENT]
    assert details["espn"]["skipped"] == [
        {"event_id": "400000004", "reason": "the game is not final (11/10 - TBD)"}
    ]
    assert len(read_datatable_rows(db_session, _plays_table(db_session, connector)).rows) == 40


@pytest.mark.asyncio
async def test_a_long_date_range_fills_one_set_of_tables_and_can_run_again(
    db_session, session_factory, connector, espn_storage, monkeypatch
):
    connector.connector_type = "espn"
    db_session.add(connector)
    db_session.commit()
    events = [EVENT, "400000091", "400000092"]
    text = (_FIXTURES / f"summary_{EVENT}.json").read_text()
    monkeypatch.setattr(
        espn_source,
        "fetch_summary",
        lambda event_id, league: (
            summary_url(event_id, league),
            json.loads(text.replace(EVENT, event_id)),
        ),
    )
    monkeypatch.setattr(
        espn_seeds,
        "fetch_scoreboard",
        lambda league, day, group: [ScoreboardEvent(event, True, "Final") for event in events],
    )
    monkeypatch.setattr(espn_source, "MAX_EVENTS_PER_SYNC", 1)
    monkeypatch.setattr(espn_date_sync, "GAME_BATCH", 1)
    config = {
        "seed_mode": "dates",
        "start_date": "2024-03-22",
        "end_date": "2024-03-22",
        "teams_table_name": "teams",
    }

    for job in ("job-1", "job-2"):
        details = await _sync(EspnSource({}, config), session_factory, connector, job)
        assert details["espn"]["games_loaded"] == 3
        games = read_datatable_rows(db_session, _espn_games_table(db_session, connector)).rows
        assert sorted(row["espn_event_id"] for row in games) == sorted(events)
        assert len(read_datatable_rows(db_session, _plays_table(db_session, connector)).rows) == 120
    tables = db_session.scalars(
        select(DataTable).where(DataTable.connector_config_id == connector.id)
    ).all()
    assert len(tables) == 3
