"""ESPN rosters table through the real governed table storage path.

Only the ESPN requests are substituted (a synthetic summary and synthetic core
API rosters); config parsing, the table commit, reads and lineage run the
actual code against Postgres.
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
from backend.core.connectors.sources.espn import source as espn_source
from backend.core.connectors.sources.espn.leagues import roster_url, summary_url
from backend.core.tables.duckdb.single import read_datatable_rows
from backend.models.assets.edges import AssetEdge
from backend.models.tables.data_tables import DataTable
from backend.tests.support.iceberg_warehouse import warehouse  # noqa: F401

pytestmark = pytest.mark.integration

EVENT = "400000001"
ROSTERS_PATH = "espn:rosters:basketball/mens-college-basketball"
_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "espn"


@pytest.fixture
def espn_requests(db_session, monkeypatch, tmp_path) -> list[tuple[int, str]]:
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
    summary = json.loads((_FIXTURES / f"summary_{EVENT}.json").read_text())
    monkeypatch.setattr(
        espn_source,
        "fetch_summary",
        lambda event_id, league: (summary_url(event_id, league), summary),
    )
    rosters: list[tuple[int, str]] = []

    def fetch_roster(league, season: int, team_id: str) -> tuple[str, list[dict[str, Any]]]:
        rosters.append((season, team_id))
        recorded = json.loads(
            (_FIXTURES / f"roster_{league.slug}_{season}_{team_id}.json").read_text()
        )
        return roster_url(league, season, team_id), recorded["athletes"]

    monkeypatch.setattr(espn_client, "fetch_roster", fetch_roster)
    return rosters


async def _sync(session_factory, connector, job_id: str) -> dict[str, Any]:
    source = EspnSource({}, {"seed_items": [EVENT], "rosters_table_name": "rosters"})
    source.bind_runtime(session_factory=session_factory, connector=connector)
    source.bind_sync_job(job_id)
    for stream in source.streams():
        _ = [record async for record in stream.read_records(SyncMode.FULL_REFRESH)]
    return source.finalize_sync(
        session_factory=session_factory, connector=connector, processed_document_ids=[]
    )


@pytest.mark.asyncio
async def test_rosters_table_holds_both_teams_season_with_roster_lineage(
    db_session, session_factory, connector, espn_requests
):
    connector.connector_type = "espn"
    db_session.add(connector)
    db_session.commit()

    details = await _sync(session_factory, connector, "rosters-1")

    assert [t["display_name"] for t in details["espn"]["tables"]] == [
        "espn_plays",
        "espn_games",
        "rosters",
    ]
    assert [(r["season"], r["team_id"], r["athletes"]) for r in details["espn"]["rosters"]] == [
        (2024, "902", 5),
        (2024, "901", 4),
    ]
    db_session.expire_all()
    table = db_session.scalars(
        select(DataTable).where(
            DataTable.connector_config_id == connector.id,
            DataTable.source_path == ROSTERS_PATH,
        )
    ).one()
    assert table.pk_columns == ["league", "season", "espn_team_id", "athlete_id"]
    rows = read_datatable_rows(db_session, table).rows
    assert len(rows) == 9
    athlete = next(row for row in rows if row["athlete_name"] == "Wyatt Fernhollow")
    assert (athlete["season"], athlete["espn_team_id"]) == (2024, "902")
    assert athlete["current_as_of"] is not None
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
    assert sorted(edge.downstream_locator["identity"]["espn_team_id"] for edge in edges) == [
        "901",
        "902",
    ]

    # A later sync reads the rosters again and upserts the same rows.
    await _sync(session_factory, connector, "rosters-2")
    assert espn_requests == [(2024, "902"), (2024, "901")] * 2
    assert len(read_datatable_rows(db_session, table).rows) == 9
