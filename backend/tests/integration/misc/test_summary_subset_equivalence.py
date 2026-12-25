"""A read served from a broader shape equals the same read built directly, on real SQL.

Both sides run the production cohort queries against published time-series
caches. "Direct" discovers and aggregates only the sources matching the read's own
filters; "served" aggregates the broader shape once, stores it as the refresh worker
does (snapshot and slices), and answers the read from that. The decoded summaries
must be identical.
"""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import fakeredis
import pyarrow as pa
import pytest

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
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
from backend.modules.ontology.timeseries import (
    cache_normalized,
    summary_projection_cache,
    summary_result_cache,
    summary_slices,
)
from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
from backend.modules.ontology.timeseries.cohort import (
    discover_cached_cohort_sources,
    summarize_cached_cohort,
)
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_cache_storage import project_value_fields
from backend.modules.ontology.timeseries.summary_projection_cache import summary_shape_id
from backend.modules.ontology.timeseries.summary_result_cache import (
    SummaryCacheContext,
    context_for_shape,
    write_cached_cohort_summaries,
)
from backend.modules.ontology.timeseries.summary_subset import read_superset_projection
from backend.modules.ontology.timeseries.summary_subset_index import ShapeDescription, index_shape

pytestmark = pytest.mark.integration

PROPERTIES = ["team", "season", "points", "minutes"]
SEASONS = {"2024-25": datetime(2024, 11, 1), "2025-26": datetime(2025, 11, 1)}
TEAMS = ["T1", "T2", "T3", "T4"]
WINDOW = {
    "key": "2025-26",
    "start": datetime(2025, 8, 1, tzinfo=UTC),
    "end": datetime(2026, 7, 31, tzinfo=UTC),
}


def _rows() -> dict[str, list]:
    """Twenty players: each plays 2025-26 for one team, some also 2024-25 elsewhere, and a few
    transfer mid-season (two teams in one season, on different dates)."""
    columns: dict[str, list] = {name: [] for name in ("playerid", "played_at", *PROPERTIES)}

    def add(player: int, season: str, team: str, offset: int, points: float | None) -> None:
        columns["playerid"].append(player)
        columns["played_at"].append(SEASONS[season] + timedelta(days=offset))
        columns["team"].append(team)
        columns["season"].append(season)
        columns["points"].append(points)
        columns["minutes"].append(None if player % 7 == 0 else float(player * 3))

    for player in range(1, 21):
        add(player, "2025-26", TEAMS[player % 4], player, float(player))
        if player % 3 == 0:
            add(player, "2024-25", TEAMS[(player + 1) % 4], player, float(player * 10))
        if player % 6 == 0:
            add(player, "2025-26", TEAMS[(player + 2) % 4], 60 + player, None)
    return columns


@pytest.fixture
def published(db_session, project, monkeypatch, acting_admin):
    """One datatable of twenty players with published string and number series."""
    now = utcnow()
    table = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="Stints",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[],
    )
    db_session.add(table)
    db_session.flush()
    tx = DataTableTransaction(
        datatable_id=table.id,
        tenant_id=project.tenant_id,
        transaction_type="snapshot",
        parquet_object_key="test/stints.parquet",
        committed_at=now,
        idempotency_key=str(uuid.uuid4()),
    )
    db_session.add(tx)
    db_session.flush()
    table.live_transaction_id = tx.id
    table.columns = [
        {"name": "playerid", "type": "INTEGER"},
        {"name": "played_at", "type": "TIMESTAMP"},
        {"name": "team", "type": "VARCHAR"},
        {"name": "season", "type": "VARCHAR"},
        {"name": "points", "type": "DOUBLE"},
        {"name": "minutes", "type": "DOUBLE"},
    ]
    definitions = [
        {
            "property": name,
            "value_column": name,
            "timestamp_column": "played_at",
            "value_type": "number" if name in ("points", "minutes") else "string",
            "shadow": "latest",
        }
        for name in PROPERTIES
    ]
    config = {
        "identity_columns": ["playerid"],
        "name_column": "playerid",
        "aggregation": "time_series",
        "time_series_properties": definitions,
    }
    mapping = TabularOntologyMapping(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        name="Stints",
        mapping_config=config,
        schema_fingerprint="schema",
        created_at=now - timedelta(days=3),
        updated_at=now - timedelta(days=3),
    )
    db_session.add(mapping)
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        source_transaction_id=tx.id,
        schema_fingerprint="schema",
        status="completed",
        completed_at=now,
        created_at=now - timedelta(days=1),
    )
    db_session.add(run)
    db_session.flush()
    fingerprint = _definition_fingerprint(definitions)
    db_session.add_all(
        EntityTimeSeriesPropertyDefinition(
            project_id=project.id,
            tenant_id=project.tenant_id,
            mapping_id=mapping.id,
            definition_fingerprint=fingerprint,
            property_name=item["property"],
            value_column=item["value_column"],
            timestamp_column="played_at",
            value_type=item["value_type"],
            shadow="latest",
        )
        for item in definitions
    )
    for player in range(1, 21):
        entity = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="person",
            canonical_name=f"Player {player}",
            properties={},
        )
        db_session.add(entity)
        db_session.flush()
        db_session.add(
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
    db_session.add(
        EntityTimeSeriesSourceRefCoverage(
            project_id=project.id,
            tenant_id=project.tenant_id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            definition_fingerprint=fingerprint,
            source_count=20,
            definition_count=len(definitions),
        )
    )
    db_session.commit()
    arrow = pa.table(_rows())

    @contextmanager
    def mapped(*_args, **_kwargs):
        yield arrow

    monkeypatch.setattr(cache_normalized, "mapped_source", mapped)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()


def _request(properties: list[str], fields: list[str] | None) -> HistorySummaryRequest:
    return HistorySummaryRequest(
        start=WINDOW["start"],
        end=WINDOW["end"],
        anchor_property="season",
        group_by=["team", "season"],
        timestamp_mode="bounds",
        include_source_refs=True,
        value_fields=fields,
        windows=[WINDOW],
    )


def _shape(project, filters, properties=PROPERTIES, fields=None) -> ShapeDescription:
    return ShapeDescription(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=None,
        property_names=frozenset(properties),
        request=_request(properties, fields),
        group_filters=filters,
        shape_dimensions={
            "cohort_entity_type": "person",
            "cohort_group_filters": {name: sorted(values) for name, values in filters.items()},
        },
    )


def _build(session, project, shape: ShapeDescription):
    """The production aggregation of a shape: discover its sources, then aggregate them."""
    properties = sorted(shape.property_names)
    sources = discover_cached_cohort_sources(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        request=shape.request,
        property_names=properties,
        group_filters=shape.group_filters,
    )
    return summarize_cached_cohort(
        session,
        sources=sources,
        project_id=project.id,
        tenant_id=project.tenant_id,
        property_names=properties,
        request=shape.request,
        group_filters=shape.group_filters,
    )


def _encoded(summaries) -> str:
    return json.dumps(
        [[str(owner), rows] for owner, rows in sorted(summaries.items(), key=lambda i: str(i[0]))],
        default=str,
    )


@pytest.fixture
def client(monkeypatch) -> fakeredis.FakeRedis:
    redis_client = fakeredis.FakeRedis()
    monkeypatch.setattr(summary_result_cache, "_client", lambda: redis_client)
    monkeypatch.setattr(summary_projection_cache, "_client", lambda: redis_client)
    monkeypatch.setattr(summary_slices, "PARTITION_MIN_CELLS", 1)
    return redis_client


def _store(session, client, project, shape: ShapeDescription) -> None:
    """Build and publish a shape exactly as the refresh worker does."""
    base = SummaryCacheContext(
        "p", stable_prefix="s", revision="r1", project_id=project.id, tenant_id=project.tenant_id
    )
    context = context_for_shape(
        base,
        property_names=shape.property_names,
        request=shape.request,
        shape_dimensions=shape.shape_dimensions,
    )
    summaries = _build(session, project, shape)
    write_cached_cohort_summaries(
        context,
        summaries,
        value_fields=shape.request.value_fields,
        request=shape.request,
        session=session,
    )
    summary_slices.publish_slices(session, context, shape, summaries)
    index_shape(
        client,
        summary_shape_id(str(context.stable_prefix), None),
        shape,
        ttl_seconds=600,
    )


ALL_FIELDS = [
    "count",
    "numeric_count",
    "sum",
    "mean",
    "min",
    "max",
    "first",
    "last",
    "source_ref_ids",
]


@pytest.mark.parametrize(
    ("served_filters", "read_filters", "read_properties", "read_fields"),
    [
        ({"season": ["2025-26"]}, {"season": ["2025-26"], "team": ["T1"]}, PROPERTIES, ALL_FIELDS),
        (
            {"season": ["2025-26"]},
            {"season": ["2025-26"], "team": ["T2", "T3"]},
            PROPERTIES,
            ["last", "sum", "numeric_count"],
        ),
        (
            {"season": ["2025-26"]},
            {"season": ["2025-26"], "team": ["T4"]},
            ["team", "season", "points"],
            ["last"],
        ),
        ({}, {"team": ["T3"]}, PROPERTIES, ALL_FIELDS),
        ({}, {"team": ["T1", "T4"], "season": ["2025-26"]}, ["team", "season", "minutes"], ["sum"]),
    ],
)
def test_the_served_read_decodes_to_the_summaries_its_own_build_produces(
    db_session,
    project,
    published,
    client,
    served_filters,
    read_filters,
    read_properties,
    read_fields,
) -> None:
    served_shape = _shape(project, served_filters, fields=ALL_FIELDS)
    read = _shape(project, read_filters, read_properties, read_fields)
    _store(db_session, client, project, served_shape)

    base = SummaryCacheContext(
        "p", stable_prefix="s2", revision="r1", project_id=project.id, tenant_id=project.tenant_id
    )
    served = read_superset_projection(
        db_session,
        base=context_for_shape(
            base,
            property_names=read.property_names,
            request=read.request,
            shape_dimensions=read.shape_dimensions,
        ),
        read=read,
    )
    direct = {
        owner: project_value_fields(rows, read.request.value_fields)
        for owner, rows in _build(db_session, project, read).items()
    }

    assert served is not None and served.fresh
    assert direct, "the fixture must give the read some rows"
    assert _encoded(served.summaries) == _encoded(direct)
