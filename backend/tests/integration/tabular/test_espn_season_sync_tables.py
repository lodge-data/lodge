"""An ESPN season sync through the real governed table storage path.

Only the ESPN requests are substituted (synthetic season team records,
conferences, rosters and a summary); discovery, config parsing, the batched
table commits, reads and lineage run the actual code against Postgres.
"""

from __future__ import annotations

import json
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.espn import EspnSource
from backend.core.connectors.sources.espn import client as espn_client
from backend.core.connectors.sources.espn import season_sync as espn_season_sync
from backend.core.connectors.sources.espn.leagues import roster_url, season_team_url, summary_url
from backend.core.tables.duckdb.single import read_datatable_rows
from backend.models.assets.edges import AssetEdge
from backend.models.tables.data_tables import DataTable
from backend.tests.support.iceberg_warehouse import warehouse  # noqa: F401

pytestmark = pytest.mark.integration

EVENT = "400000001"
LEAGUE = "basketball/mens-college-basketball"
SCHEDULED = "401999999"
_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "espn"


def _fixture(name: str) -> dict[str, Any]:
    return json.loads((_FIXTURES / f"{name}.json").read_text())


@pytest.fixture
def espn_requests(db_session, monkeypatch, tmp_path) -> list[str]:
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    connection = db_session.connection()
    monkeypatch.setattr(
        "backend.core.db.session._session_factory",
        lambda: Session(bind=connection, join_transaction_mode="create_savepoint"),
    )
    for name in ("resource_operation", "storage_capacity", "storage_release"):
        monkeypatch.setattr(
            f"backend.core.tables.iceberg.metered_fileio.{name}", lambda **kw: nullcontext()
        )
    requests: list[str] = []
    summaries = {EVENT: _fixture(f"summary_{EVENT}"), SCHEDULED: _fixture("summary_scheduled")}

    def fetch_summary(event_id: str, league) -> tuple[str, dict[str, Any]]:
        requests.append(f"summary {event_id}")
        return summary_url(event_id, league), summaries[event_id]

    def fetch_season_team(league, season: int, team_id: str):
        requests.append(f"team {team_id}")
        record = _fixture(f"season_team_{league.slug}_{season}_{team_id}")
        return season_team_url(league, season, team_id), record

    def fetch_roster(league, season: int, team_id: str):
        requests.append(f"roster {team_id}")
        athletes = _fixture(f"roster_{league.slug}_{season}_{team_id}")["athletes"]
        return roster_url(league, season, team_id), athletes

    monkeypatch.setattr(espn_client, "fetch_season_team_ids", lambda league, season: ["901", "902"])
    monkeypatch.setattr(espn_client, "fetch_season_team", fetch_season_team)
    monkeypatch.setattr(
        espn_client,
        "fetch_group",
        lambda league, season, kind, group_id: _fixture(
            f"group_{league.slug}_{season}_{kind}_{group_id}"
        ),
    )
    monkeypatch.setattr(espn_client, "fetch_roster", fetch_roster)
    monkeypatch.setattr(
        espn_client, "fetch_team_event_ids", lambda league, season, team_id: [EVENT, SCHEDULED]
    )
    monkeypatch.setattr(espn_client, "fetch_summary", fetch_summary)
    monkeypatch.setattr(espn_season_sync, "GAME_BATCH", 1)
    return requests


async def _sync(session_factory, connector, job_id: str) -> dict[str, Any]:
    source = EspnSource(
        {},
        {
            "league": LEAGUE,
            "seed_mode": "season",
            "seasons": [2024],
            "teams_table_name": "teams",
            "team_seasons_table_name": "team_seasons",
            "rosters_table_name": "rosters",
        },
    )
    source.bind_runtime(session_factory=session_factory, connector=connector)
    source.bind_sync_job(job_id)
    for stream in source.streams():
        _ = [record async for record in stream.read_records(SyncMode.FULL_REFRESH)]
    return source.finalize_sync(
        session_factory=session_factory, connector=connector, processed_document_ids=[]
    )


def _table(db_session, connector, path: str) -> DataTable:
    return db_session.scalars(
        select(DataTable).where(
            DataTable.connector_config_id == connector.id,
            DataTable.source_path == path,
        )
    ).one()


def _edges(db_session, connector, table: DataTable) -> list[AssetEdge]:
    return [
        edge
        for edge in db_session.scalars(
            select(AssetEdge).where(
                AssetEdge.upstream_id == connector.id,
                AssetEdge.downstream_id == table.id,
            )
        )
        if edge.locator
    ]


@pytest.mark.asyncio
async def test_a_season_sync_writes_every_team_roster_and_final_game_with_lineage(
    db_session, session_factory, connector, espn_requests
):
    connector.connector_type = "espn"
    db_session.add(connector)
    db_session.commit()

    details = (await _sync(session_factory, connector, "season-1"))["espn"]

    assert [t["display_name"] for t in details["tables"]] == [
        "teams",
        "team_seasons",
        "rosters",
        "espn_plays",
        "espn_games",
    ]
    assert details["seasons"] == [
        {
            "season": 2024,
            "teams": 2,
            "rosters": 2,
            "athletes": 9,
            "teams_without_roster": [],
            "games_listed": 2,
            "games_loaded": 1,
            "games_not_final": 1,
            "games_skipped": 0,
        }
    ]
    db_session.expire_all()

    team_seasons = _table(db_session, connector, f"espn:team_seasons:{LEAGUE}")
    assert team_seasons.pk_columns == ["league", "season", "espn_team_id"]
    rows = {row["espn_team_id"]: row for row in read_datatable_rows(db_session, team_seasons).rows}
    assert (rows["902"]["group_name"], rows["901"]["group_name"]) == (
        "Northern Conference",
        "Southern Conference",
    )
    assert sorted(
        edge.downstream_locator["identity"]["espn_team_id"]
        for edge in _edges(db_session, connector, team_seasons)
    ) == ["901", "902"]

    teams = _table(db_session, connector, f"espn:teams:{LEAGUE}")
    assert sorted(row["name"] for row in read_datatable_rows(db_session, teams).rows) == [
        "Lakemont Herons",
        "Northfield Otters",
    ]
    assert {edge.locator["record_id"] for edge in _edges(db_session, connector, teams)} == {
        "2024:901",
        "2024:902",
    }

    rosters = _table(db_session, connector, f"espn:rosters:{LEAGUE}")
    assert len(read_datatable_rows(db_session, rosters).rows) == 9
    games = _table(db_session, connector, "espn:games")
    assert [row["espn_event_id"] for row in read_datatable_rows(db_session, games).rows] == [EVENT]
    plays = _table(db_session, connector, "espn:plays:basketball")
    assert len(read_datatable_rows(db_session, plays).rows) == 40

    # Re-running the season upserts the same rows.
    await _sync(session_factory, connector, "season-2")
    assert espn_requests.count(f"summary {EVENT}") == 2
    assert len(read_datatable_rows(db_session, rosters).rows) == 9
    assert len(read_datatable_rows(db_session, team_seasons).rows) == 2
    assert len(read_datatable_rows(db_session, plays).rows) == 40
