"""A seeded roster history published the way a tabular time-series mapping is.

The dataset has the shape of a published per-stint projection: one observation
per entity, season and team, carrying the team, season, gender, position, class
year, minutes share and the first and last game dates. It is generated, not
recorded: careers with stays, moves, mid-season moves, departures, arrivals,
missing class years, missing shares, a missing last game and overlapping stints.
"""

from __future__ import annotations

import random
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import pyarrow as pa
from sqlmodel import Session, select

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition,
    EntityTimeSeriesSourceRef,
    EntityTimeSeriesSourceRefCoverage,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.tabular_mapping.materialization.time_series import (
    _definition_fingerprint,
)
from backend.modules.ontology.timeseries import cache_normalized
from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping

SEASONS = ["2023-24", "2024-25", "2025-26"]
POSITIONS = ["G", "F", "C"]
CLASS_YEARS = ["Freshman", "Sophomore", "Junior", "Senior"]
PROPERTIES = [
    "sp_gender",
    "sp_season",
    "sp_team_id",
    "sp_position",
    "sp_class_year",
    "sp_minutes_share",
    "sp_first_game",
    "sp_last_game",
]


def season_window(season: str) -> dict[str, str]:
    year = int(season[:4])
    return {
        "key": season,
        "start": f"{year}-08-01T00:00:00Z",
        "end": f"{year + 1}-07-31T23:59:59.999Z",
    }


@dataclass
class Stint:
    player: int
    season: str
    team: str
    gender: str
    position: str
    class_year: str | None
    share: float | None
    first_game: str
    last_game: str | None


@dataclass
class Dataset:
    stints: list[Stint] = field(default_factory=list)
    entity_by_player: dict[int, uuid.UUID] = field(default_factory=dict)
    mapping_id: uuid.UUID | None = None


def generate(players: int, seed: int = 7) -> list[Stint]:
    rng = random.Random(seed)
    # About fifteen players per team-season, as on a real roster.
    teams = max(8, players // 15)
    stints: list[Stint] = []
    for player in range(1, players + 1):
        gender = "MALE" if player % 4 else "FEMALE"
        position = POSITIONS[player % 3]
        first = rng.randrange(len(SEASONS))
        last = rng.randrange(first, len(SEASONS))
        team = f"T{rng.randrange(teams)}"
        class_index = rng.randrange(4)
        for season_index in range(first, last + 1):
            season = SEASONS[season_index]
            year = int(season[:4])
            if season_index > first and rng.random() < 0.3:
                team = f"T{rng.randrange(teams)}"
            class_year = (
                None if rng.random() < 0.06 else CLASS_YEARS[min(3, class_index + season_index)]
            )
            share = None if rng.random() < 0.05 else round(rng.uniform(0, 0.3), 4)
            roll = rng.random()
            if roll < 0.06:
                # A mid-season move, sequenced (or overlapping for one in five).
                # One stint per team and season, as the projection publishes them.
                second = f"T{(int(team[1:]) + 1 + rng.randrange(teams - 1)) % teams}"
                overlap = rng.random() < 0.2
                stints.append(
                    Stint(
                        player,
                        season,
                        team,
                        gender,
                        position,
                        class_year,
                        share,
                        f"{year}-11-0{1 + player % 8}",
                        f"{year + 1}-01-1{player % 9}" if overlap else f"{year}-12-2{player % 9}",
                    )
                )
                team = second
                stints.append(
                    Stint(
                        player,
                        season,
                        team,
                        gender,
                        position,
                        class_year,
                        None if share is None else round(rng.uniform(0, 0.3), 4),
                        f"{year + 1}-01-0{1 + player % 8}",
                        f"{year + 1}-03-0{1 + player % 8}",
                    )
                )
                continue
            last_game = (
                None
                if roll > 0.98 or (player % 23 == 0 and season_index < last)
                else f"{year + 1}-03-0{1 + player % 8}"
            )
            stints.append(
                Stint(
                    player,
                    season,
                    team,
                    gender,
                    position,
                    class_year,
                    share,
                    f"{year}-11-0{1 + player % 8}",
                    last_game,
                )
            )
    return stints


def publish(session: Session, project: Project, monkeypatch: Any, stints: list[Stint]) -> Dataset:
    """Publish the stints as a time-series mapping and build its caches, as materialization does."""

    now = utcnow()
    table = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="Roster history",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": "playerid", "type": "INTEGER"},
            {"name": "observed_at", "type": "TIMESTAMP"},
            *[
                {"name": name, "type": "DOUBLE" if name == "sp_minutes_share" else "VARCHAR"}
                for name in PROPERTIES
            ],
        ],
    )
    session.add(table)
    session.flush()
    transaction = DataTableTransaction(
        datatable_id=table.id,
        tenant_id=project.tenant_id,
        transaction_type="snapshot",
        parquet_object_key="test/roster-history.parquet",
        committed_at=now,
        idempotency_key=str(uuid.uuid4()),
    )
    session.add(transaction)
    session.flush()
    table.live_transaction_id = transaction.id
    definitions = [
        {
            "property": name,
            "value_column": name,
            "timestamp_column": "observed_at",
            "value_type": "number" if name == "sp_minutes_share" else "string",
            "shadow": "latest",
        }
        for name in PROPERTIES
    ]
    mapping = TabularOntologyMapping(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        name="Roster history",
        mapping_config={
            "identity_columns": ["playerid"],
            "name_column": "playerid",
            "aggregation": "time_series",
            "time_series_properties": definitions,
        },
        schema_fingerprint="schema",
        created_at=now - timedelta(days=3),
        updated_at=now - timedelta(days=3),
    )
    session.add(mapping)
    session.flush()
    run = TabularOntologyMaterializationRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        source_transaction_id=transaction.id,
        schema_fingerprint="schema",
        status="completed",
        completed_at=now,
        created_at=now - timedelta(days=1),
    )
    session.add(run)
    session.flush()
    fingerprint = _definition_fingerprint(definitions)
    session.add_all(
        EntityTimeSeriesPropertyDefinition(
            project_id=project.id,
            tenant_id=project.tenant_id,
            mapping_id=mapping.id,
            definition_fingerprint=fingerprint,
            property_name=item["property"],
            value_column=item["value_column"],
            timestamp_column="observed_at",
            value_type=item["value_type"],
            shadow="latest",
        )
        for item in definitions
    )
    dataset = Dataset(stints=stints)
    for player in sorted({stint.player for stint in stints}):
        entity = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="person",
            canonical_name=f"Player {player}",
            properties={},
        )
        session.add(entity)
        session.flush()
        dataset.entity_by_player[player] = entity.id
        session.add(
            EntityTimeSeriesSourceRef(
                project_id=project.id,
                tenant_id=project.tenant_id,
                mapping_id=mapping.id,
                datatable_id=table.id,
                entity_id=entity.id,
                definition_fingerprint=fingerprint,
                identity_filter_key=f"player-{player}",
                identity_filter={"playerid": player},
            )
        )
    session.add(
        EntityTimeSeriesSourceRefCoverage(
            project_id=project.id,
            tenant_id=project.tenant_id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            definition_fingerprint=fingerprint,
            source_count=len(dataset.entity_by_player),
            definition_count=len(definitions),
        )
    )
    session.commit()
    dataset.mapping_id = mapping.id
    _build_caches(session, project, monkeypatch, mapping.id, stints)
    return dataset


def republish(
    session: Session, project: Project, monkeypatch: Any, dataset: Dataset, stints: list[Stint]
) -> None:
    """Publish new rows to the same mapping: a new transaction, run and coverage revision."""

    mapping = session.get(TabularOntologyMapping, dataset.mapping_id)
    assert mapping is not None
    table = session.get(DataTable, mapping.datatable_id)
    assert table is not None
    now = utcnow()
    transaction = DataTableTransaction(
        datatable_id=table.id,
        tenant_id=project.tenant_id,
        transaction_type="snapshot",
        parquet_object_key="test/roster-history-2.parquet",
        committed_at=now,
        idempotency_key=str(uuid.uuid4()),
    )
    session.add(transaction)
    session.flush()
    table.live_transaction_id = transaction.id
    run = TabularOntologyMaterializationRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        source_transaction_id=transaction.id,
        schema_fingerprint="schema",
        status="completed",
        completed_at=now,
        created_at=now,
    )
    session.add(run)
    session.flush()
    coverage = session.exec(
        select(EntityTimeSeriesSourceRefCoverage).where(
            EntityTimeSeriesSourceRefCoverage.mapping_id == mapping.id
        )
    ).one()
    coverage.materialization_run_id = run.id
    session.add_all([table, coverage])
    session.commit()
    dataset.stints = stints
    _build_caches(session, project, monkeypatch, mapping.id, stints)


def _build_caches(
    session: Session, project: Project, monkeypatch: Any, mapping_id: uuid.UUID, stints: list[Stint]
) -> None:
    columns: dict[str, list[Any]] = {
        "playerid": [],
        "observed_at": [],
        **{n: [] for n in PROPERTIES},
    }
    for stint in sorted(stints, key=lambda item: (item.player, item.first_game)):
        columns["playerid"].append(stint.player)
        columns["observed_at"].append(datetime.fromisoformat(stint.first_game + "T12:00:00"))
        columns["sp_gender"].append(stint.gender)
        columns["sp_season"].append(stint.season)
        columns["sp_team_id"].append(stint.team)
        columns["sp_position"].append(stint.position)
        columns["sp_class_year"].append(stint.class_year)
        columns["sp_minutes_share"].append(stint.share)
        columns["sp_first_game"].append(stint.first_game)
        columns["sp_last_game"].append(stint.last_game)
    arrow = pa.table(columns)

    @contextmanager
    def mapped(*_args: Any, **_kwargs: Any):
        yield arrow

    monkeypatch.setattr(cache_normalized, "mapped_source", mapped)
    rebuild_cache_for_mapping(
        session, mapping_id=mapping_id, tenant_id=project.tenant_id, now=utcnow()
    )
    session.commit()


__all__ = [
    "CLASS_YEARS",
    "POSITIONS",
    "PROPERTIES",
    "SEASONS",
    "Dataset",
    "Stint",
    "generate",
    "publish",
    "republish",
    "season_window",
]
