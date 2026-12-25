"""Real COPY and reads for normalized time-series source caches."""

import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pyarrow as pa
import pytest
from sqlmodel import select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTimeSeriesCache,
    EntityTimeSeriesPropertyRef,
)
from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesPropertyDefinition
from backend.modules.ontology.timeseries import cache_normalized, cohort_execution
from backend.modules.ontology.timeseries import cohort as cohort_module
from backend.modules.ontology.timeseries.cache_read import load_cached_series
from backend.modules.ontology.timeseries.cache_window_read import load_cached_series_window
from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
from backend.modules.ontology.timeseries.cohort import (
    CohortSource,
    discover_cached_cohort_sources,
    summarize_cached_cohort,
)
from backend.modules.ontology.timeseries.cohort_chunks import owner_preserving_chunks
from backend.modules.ontology.timeseries.cohort_queries import (
    UNIQUE_SOURCE_COHORT_SUMMARY_QUERY,
)
from backend.modules.ontology.timeseries.snapshot_cache_read import load_cached_snapshots
from backend.modules.ontology.timeseries.source_refs import (
    list_entity_timeseries_refs,
    source_property_view,
)
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_cache_read import summarize_cached_series
from tests.api.tabular.test_tabular_virtual_property_provenance import fixture

pytestmark = pytest.mark.integration


@pytest.fixture
def summary_tenant(project):
    with tenant_scope(project.tenant_id):
        yield


def prepare(session, project, monkeypatch):
    entity, _, source, coverage, mapping, _, accepted, tx = fixture(session, project)
    table = session.get(DataTable, mapping.datatable_id)
    table.live_transaction_id = tx.id
    table.columns = [
        {"name": "playerid", "type": "INTEGER"},
        {"name": "played_at", "type": "TIMESTAMP"},
        {"name": "points", "type": "DOUBLE"},
    ]
    session.add(table)
    session.commit()
    arrow = pa.table(
        {
            "playerid": [1, 1, 1],
            "played_at": [datetime(2023, 3, 1), datetime(2023, 1, 1), None],
            "points": [9.0, 3.0, 7.0],
        }
    )

    @contextmanager
    def mapped(*_args, **_kwargs):
        yield arrow

    monkeypatch.setattr(cache_normalized, "mapped_source", mapped)
    definition = session.exec(
        select(EntityTimeSeriesPropertyDefinition).where(
            EntityTimeSeriesPropertyDefinition.mapping_id == mapping.id,
        )
    ).one()
    ref = source_property_view(source, definition, accepted.id)
    return table, source, coverage, mapping, ref


def test_normalized_source_copy_is_readable_without_legacy_ref(db_session, project, monkeypatch):
    table, source, _, mapping, ref = prepare(db_session, project, monkeypatch)
    result = rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()
    assert result.rows_written == 1
    assert result.observations == 3
    cache = db_session.get(EntityTimeSeriesCache, ref.id)
    assert cache.ref_id is None
    assert cache.source_ref_id == source.id
    assert cache.source_transaction_id == table.live_transaction_id
    loaded = load_cached_series(db_session, refs=[ref])[ref.id]
    assert loaded.values == [3.0, 9.0]
    assert loaded.at(datetime(2023, 2, 1))[0] == 3.0


def test_normalized_source_copy_requires_a_committed_transaction(db_session, project, monkeypatch):
    table, _, _, mapping, _ = prepare(db_session, project, monkeypatch)
    table.live_transaction_id = None
    db_session.add(table)
    db_session.commit()

    with pytest.raises(ValueError, match="no committed transaction"):
        rebuild_cache_for_mapping(
            db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
        )


def test_snapshot_cache_returns_scalar_point_and_bounds(db_session, project, monkeypatch):
    from sqlalchemy import event

    _, _, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()

    statements = []
    bound_as_of = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if "(cache.observed_at)[1] AS first_observed_at" in statement:
            statements.append(statement)
            bound_as_of.append(parameters["as_of"])

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        snapshot = load_cached_snapshots(
            db_session,
            refs=[ref],
            as_of=datetime(2023, 1, 31, 18, tzinfo=timezone(timedelta(hours=-6))),
        )[ref.id]
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    assert snapshot.value == 3.0
    assert snapshot.observed_at == datetime(2023, 1, 1)
    assert snapshot.first_observed_at == datetime(2023, 1, 1)
    assert snapshot.last_observed_at == datetime(2023, 3, 1)
    assert len(statements) == 1
    assert "SELECT cache.observed_at," not in statements[0]
    assert "ELSE point.position" in statements[0]
    assert bound_as_of == [datetime(2023, 2, 1)]


def test_snapshot_cache_latest_point_skips_array_expansion(db_session, project, monkeypatch):
    from sqlalchemy import event

    _, _, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if "(cache.observed_at)[1] AS first_observed_at" in statement:
            statements.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        snapshot = load_cached_snapshots(db_session, refs=[ref], as_of=datetime(2024, 1, 1))[ref.id]
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    assert snapshot.value == 9.0
    assert snapshot.observed_at == datetime(2023, 3, 1)
    assert snapshot.first_observed_at == datetime(2023, 1, 1)
    assert snapshot.last_observed_at == datetime(2023, 3, 1)
    assert len(statements) == 1
    assert "ON (cache.observed_at)[tail.position] >" in statements[0]


def test_window_cache_slices_in_postgres_and_keeps_predecessor_and_bounds(
    db_session, project, monkeypatch
):
    _, _, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()

    loaded = load_cached_series_window(
        db_session,
        refs=[ref],
        start=datetime(2023, 2, 1),
        end=datetime(2023, 4, 1),
    )[ref.id]

    assert loaded.observed_at == [datetime(2023, 1, 1), datetime(2023, 3, 1)]
    assert loaded.values == [3.0, 9.0]
    assert loaded.first_observed_at == datetime(2023, 1, 1)
    assert loaded.last_observed_at == datetime(2023, 3, 1)


def test_window_cache_returns_only_predecessor_when_window_has_no_points(
    db_session, project, monkeypatch
):
    _, _, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()

    loaded = load_cached_series_window(
        db_session,
        refs=[ref],
        start=datetime(2023, 4, 1),
        end=datetime(2023, 5, 1),
    )[ref.id]

    assert loaded.observed_at == [datetime(2023, 3, 1)]
    assert loaded.values == [9.0]
    assert loaded.first_observed_at == datetime(2023, 1, 1)
    assert loaded.last_observed_at == datetime(2023, 3, 1)


@pytest.mark.usefixtures("summary_tenant")
def test_cached_summary_aggregates_aligned_values_in_postgres(db_session, project, monkeypatch):
    _, _, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()

    summaries = summarize_cached_series(
        db_session,
        refs_by_owner={ref.entity_id: [ref]},
        request=HistorySummaryRequest(
            start=datetime(2023, 1, 1, tzinfo=timezone.utc),
            end=datetime(2023, 3, 31, tzinfo=timezone.utc),
            anchor_property="score",
        ),
    )

    assert summaries is not None
    assert summaries[ref.entity_id] == [
        {
            "group": {},
            "observation_count": 2,
            "timestamps": [
                "2023-01-01T00:00:00+00:00",
                "2023-03-01T00:00:00+00:00",
            ],
            "values": {
                "score": {
                    "count": 2,
                    "numeric_count": 2,
                    "sum": 12.0,
                    "mean": 6.0,
                    "min": 3.0,
                    "max": 9.0,
                    "first": 3.0,
                    "last": 9.0,
                    "source_ref_ids": [str(ref.id)],
                }
            },
        }
    ]


@pytest.mark.usefixtures("summary_tenant")
def test_cached_summary_can_omit_timestamps_and_source_references(db_session, project, monkeypatch):
    _, _, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()

    summaries = summarize_cached_series(
        db_session,
        refs_by_owner={ref.entity_id: [ref]},
        request=HistorySummaryRequest(
            start=datetime(2023, 1, 1, tzinfo=timezone.utc),
            end=datetime(2023, 3, 31, tzinfo=timezone.utc),
            anchor_property="score",
            timestamp_mode="none",
            include_source_refs=False,
        ),
    )

    assert summaries is not None
    assert summaries[ref.entity_id][0]["timestamps"] == []
    assert summaries[ref.entity_id][0]["values"]["score"]["source_ref_ids"] == []


@pytest.mark.usefixtures("summary_tenant")
def test_cached_summary_partitions_named_windows_in_one_read(db_session, project, monkeypatch):
    _, _, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()

    summaries = summarize_cached_series(
        db_session,
        refs_by_owner={ref.entity_id: [ref]},
        request=HistorySummaryRequest(
            start=datetime(2023, 1, 1, tzinfo=timezone.utc),
            end=datetime(2023, 3, 31, tzinfo=timezone.utc),
            anchor_property="score",
            windows=[
                {
                    "key": "first",
                    "start": datetime(2023, 1, 1, tzinfo=timezone.utc),
                    "end": datetime(2023, 2, 28, tzinfo=timezone.utc),
                },
                {
                    "key": "second",
                    "start": datetime(2023, 3, 1, tzinfo=timezone.utc),
                    "end": datetime(2023, 3, 31, tzinfo=timezone.utc),
                },
            ],
        ),
    )

    assert summaries is not None
    assert [(row["window"], row["values"]["score"]["sum"]) for row in summaries[ref.entity_id]] == [
        ("first", 3.0),
        ("second", 9.0),
    ]


def test_cached_cohort_discovers_and_summarizes_published_sources(db_session, project, monkeypatch):
    _, source, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()
    request = HistorySummaryRequest(
        start=datetime(2023, 1, 1, tzinfo=timezone.utc),
        end=datetime(2023, 3, 31, tzinfo=timezone.utc),
        anchor_property="score",
        timestamp_mode="bounds",
        include_source_refs=False,
    )

    sources = discover_cached_cohort_sources(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        request=request,
        property_names=["score"],
        group_filters={},
    )
    summaries = summarize_cached_cohort(
        db_session,
        sources=sources,
        project_id=project.id,
        tenant_id=project.tenant_id,
        property_names=["score"],
        request=request,
        group_filters={},
    )

    assert [(row.source_ref_id, row.owner_id) for row in sources] == [(source.id, ref.entity_id)]
    assert summaries[ref.entity_id][0]["observation_count"] == 2
    assert summaries[ref.entity_id][0]["timestamps"] == [
        "2023-01-01T00:00:00+00:00",
        "2023-03-01T00:00:00+00:00",
    ]
    assert summaries[ref.entity_id][0]["values"]["score"]["sum"] == 12.0


def test_cached_cohort_partitions_named_windows_in_one_read(db_session, project, monkeypatch):
    _, source, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()
    request = HistorySummaryRequest(
        start=datetime(2023, 1, 1, tzinfo=timezone.utc),
        end=datetime(2023, 3, 31, tzinfo=timezone.utc),
        anchor_property="score",
        windows=[
            {
                "key": "first",
                "start": datetime(2023, 1, 1, tzinfo=timezone.utc),
                "end": datetime(2023, 2, 28, tzinfo=timezone.utc),
            },
            {
                "key": "second",
                "start": datetime(2023, 3, 1, tzinfo=timezone.utc),
                "end": datetime(2023, 3, 31, tzinfo=timezone.utc),
            },
        ],
    )
    summaries = summarize_cached_cohort(
        db_session,
        sources=[CohortSource(source.id, ref.entity_id, ref.entity_id)],
        project_id=project.id,
        tenant_id=project.tenant_id,
        property_names=["score"],
        request=request,
        group_filters={},
    )

    assert [(row["window"], row["values"]["score"]["sum"]) for row in summaries[ref.entity_id]] == [
        ("first", 3.0),
        ("second", 9.0),
    ]


def test_cached_cohort_ignores_superseded_mapping_versions(db_session, project, monkeypatch):
    _, _, _, mapping, _ = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    mapping.status = "superseded"
    db_session.add(mapping)
    db_session.commit()
    request = HistorySummaryRequest(
        start=datetime(2023, 1, 1, tzinfo=timezone.utc),
        end=datetime(2023, 3, 31, tzinfo=timezone.utc),
        anchor_property="score",
    )

    assert (
        discover_cached_cohort_sources(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            request=request,
            property_names=["score"],
            group_filters={},
        )
        == []
    )


def test_cached_cohort_only_uses_overlap_plan_for_multi_source_owners(
    db_session, project, monkeypatch
):
    unique_owner = uuid.uuid4()
    overlap_owner = uuid.uuid4()
    sources = [
        CohortSource(uuid.uuid4(), uuid.uuid4(), unique_owner),
        CohortSource(uuid.uuid4(), uuid.uuid4(), overlap_owner),
        CohortSource(uuid.uuid4(), uuid.uuid4(), overlap_owner),
    ]
    calls = []

    def capture(_session, *, query, sources, **_kwargs):
        calls.append((query, list(sources)))
        return []

    monkeypatch.setattr(cohort_execution, "query_cohort_rows", capture)
    summarize_cached_cohort(
        db_session,
        sources=sources,
        project_id=project.id,
        tenant_id=project.tenant_id,
        property_names=["score"],
        request=HistorySummaryRequest(
            start=datetime(2023, 1, 1, tzinfo=timezone.utc),
            end=datetime(2023, 3, 31, tzinfo=timezone.utc),
            anchor_property="score",
        ),
        group_filters={},
    )

    unique_call = next(call for call in calls if call[0] is UNIQUE_SOURCE_COHORT_SUMMARY_QUERY)
    overlap_call = next(call for call in calls if call[0] is cohort_module._COHORT_SUMMARY_QUERY)
    assert unique_call[1] == [sources[0]]
    assert overlap_call[1] == sources[1:]


def test_overlap_chunks_never_split_a_canonical_owner():
    owners = [uuid.uuid4() for _ in range(3)]
    sources = [
        CohortSource(uuid.uuid4(), uuid.uuid4(), owner) for owner in owners for _ in range(2)
    ]

    chunks = owner_preserving_chunks(sources, target_size=3)

    assert [len(chunk) for chunk in chunks] == [2, 2, 2]
    chunk_by_owner = {
        source.owner_id: index for index, chunk in enumerate(chunks) for source in chunk
    }
    assert set(chunk_by_owner) == set(owners)
    assert all(
        len({chunk_by_owner[source.owner_id] for source in sources if source.owner_id == owner})
        == 1
        for owner in owners
    )


def test_cached_cohort_executes_overlap_owners_in_bounded_chunks(db_session, project, monkeypatch):
    owners = [uuid.uuid4() for _ in range(3)]
    sources = [
        CohortSource(uuid.uuid4(), uuid.uuid4(), owner) for owner in owners for _ in range(2)
    ]
    calls = []

    def capture(_session, *, query, sources, **_kwargs):
        calls.append((query, list(sources)))
        return []

    monkeypatch.setattr(cohort_module, "COHORT_QUERY_CHUNK_SIZE", 3)
    monkeypatch.setattr(cohort_execution, "query_cohort_rows", capture)
    summarize_cached_cohort(
        db_session,
        sources=sources,
        project_id=project.id,
        tenant_id=project.tenant_id,
        property_names=["score"],
        request=HistorySummaryRequest(
            start=datetime(2023, 1, 1, tzinfo=timezone.utc),
            end=datetime(2023, 3, 31, tzinfo=timezone.utc),
            anchor_property="score",
        ),
        group_filters={},
    )

    assert len(calls) == 3
    assert all(query is cohort_module._COHORT_SUMMARY_QUERY for query, _ in calls)
    assert sorted(len(chunk) for _, chunk in calls) == [2, 2, 2]
    assert {source.owner_id for _, chunk in calls for source in chunk} == set(owners)


@pytest.mark.usefixtures("summary_tenant")
def test_cached_summary_keeps_the_first_value_at_a_duplicate_timestamp(
    db_session, project, monkeypatch
):
    _, _, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    cache = db_session.get(EntityTimeSeriesCache, ref.id)
    stamp = datetime(2023, 1, 1)
    cache.observed_at = [stamp, stamp]
    cache.value_number = [3.0, 9.0]
    db_session.add(cache)
    db_session.commit()

    summaries = summarize_cached_series(
        db_session,
        refs_by_owner={ref.entity_id: [ref]},
        request=HistorySummaryRequest(
            start=datetime(2023, 1, 1, tzinfo=timezone.utc),
            end=datetime(2023, 1, 1, tzinfo=timezone.utc),
            anchor_property="score",
        ),
    )

    assert summaries is not None
    assert summaries[ref.entity_id][0]["observation_count"] == 1
    assert summaries[ref.entity_id][0]["values"]["score"]["first"] == 3.0


def test_snapshot_cache_rejects_malformed_parallel_arrays(db_session, project, monkeypatch):
    _, _, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()
    cache = db_session.get(EntityTimeSeriesCache, ref.id)
    cache.value_number = [3.0]
    db_session.add(cache)
    db_session.commit()

    assert load_cached_snapshots(db_session, refs=[ref], as_of=datetime(2023, 2, 1)) == {}


def test_unknown_projected_property_does_not_invalidate_normalized_refs(
    db_session, project, monkeypatch
):
    _table, source, _coverage, _mapping, _ref = prepare(db_session, project, monkeypatch)

    refs = list_entity_timeseries_refs(
        db_session,
        entity_ids=[source.entity_id],
        project_id=project.id,
        tenant_id=project.tenant_id,
        property_names={"score", "property_that_is_not_mapped"},
    )

    assert [ref.property_name for ref in refs[source.entity_id]] == ["score"]


def test_normalized_ref_read_does_not_preflight_all_legacy_mappings(
    db_session, project, monkeypatch
):
    from sqlalchemy import event

    _, source, _, _, _ = prepare(db_session, project, monkeypatch)
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.lstrip())

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        refs = list_entity_timeseries_refs(
            db_session,
            entity_ids=[source.entity_id],
            project_id=project.id,
            tenant_id=project.tenant_id,
            property_names={"score"},
        )
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    assert [ref.property_name for ref in refs[source.entity_id]] == ["score"]
    assert not any(
        statement.startswith("SELECT entity_timeseries_property_refs.mapping_id \nFROM")
        for statement in statements
    )


def test_cache_read_binds_complete_id_list_without_expanding_sql(db_session, project, monkeypatch):
    from sqlalchemy import event

    _, _, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()
    captured = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if "timeseries_cache_ref_ids" in parameters:
            captured.append((statement, parameters["timeseries_cache_ref_ids"]))

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        loaded = load_cached_series(db_session, refs=[ref] * 1000)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert loaded[ref.id].values == [3.0, 9.0]
    assert len(captured) == 1
    statement, ids = captured[0]
    assert len(statement) < 10_000
    assert "JOIN LATERAL" in statement
    assert "unnest(" in statement
    assert "OFFSET" in statement
    assert "UNION ALL" in statement
    assert "IS DISTINCT FROM wanted_refs.ref_id" in statement
    assert "ANY (" not in statement
    assert list(ids) == [ref.id]


def test_projected_refs_validate_unrequested_publication_definitions(
    db_session, project, monkeypatch
):
    import uuid

    _, source, coverage, mapping, _ = prepare(db_session, project, monkeypatch)
    definition = db_session.exec(
        select(EntityTimeSeriesPropertyDefinition).where(
            EntityTimeSeriesPropertyDefinition.mapping_id == mapping.id
        )
    ).one()
    unrequested = EntityTimeSeriesPropertyDefinition(
        **{**definition.model_dump(), "id": uuid.uuid4(), "property_name": "other_score"}
    )
    coverage.definition_count = 2
    db_session.add_all([unrequested, coverage])
    db_session.commit()

    def projected():
        return list_entity_timeseries_refs(
            db_session,
            entity_ids=[source.entity_id],
            project_id=project.id,
            tenant_id=project.tenant_id,
            property_names={"score"},
        )

    assert [ref.property_name for ref in projected()[source.entity_id]] == ["score"]
    db_session.delete(unrequested)
    db_session.commit()
    assert projected().get(source.entity_id, []) == []


@pytest.mark.parametrize(
    "change", ["source_transaction", "source_definition", "source_updated", "archived"]
)
def test_changed_source_does_not_serve_stale_cache(db_session, project, monkeypatch, change):
    table, source, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()
    if change == "source_transaction":
        table.live_transaction_id = None
        db_session.add(table)
    elif change == "archived":
        table.archived_at = utcnow()
        db_session.add(table)
    else:
        db_session.add(source)
        if change == "source_definition":
            source.definition_fingerprint = "changed"
        else:
            source.updated_at = utcnow() + timedelta(seconds=1)
    db_session.commit()
    assert load_cached_series(db_session, refs=[ref]) == {}
    assert load_cached_snapshots(db_session, refs=[ref], as_of=datetime(2023, 2, 1)) == {}


def test_incomplete_published_definitions_fail_before_writing(db_session, project, monkeypatch):
    _, _, coverage, mapping, _ = prepare(db_session, project, monkeypatch)
    coverage.definition_count += 1
    db_session.add(coverage)
    db_session.commit()
    with pytest.raises(ValueError, match="Incomplete"):
        rebuild_cache_for_mapping(
            db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
        )


def test_restart_reuses_committed_page_and_unchanged_run_skips_source(
    db_session, project, monkeypatch
):
    import uuid

    from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef

    _, source, coverage, mapping, _ = prepare(db_session, project, monkeypatch)
    second = EntityTimeSeriesSourceRef(
        **{**source.model_dump(), "id": uuid.uuid4(), "identity_filter_key": "second-bucket"}
    )
    coverage.source_count = 2
    db_session.add_all([second, coverage])
    db_session.commit()
    monkeypatch.setattr(cache_normalized, "_SOURCE_PAGE_SIZE", 1)

    def interrupt(processed, total, written):
        db_session.commit()
        assert (processed, total, written) == (1, 2, 1)
        raise InterruptedError("worker stopped after a committed page")

    with pytest.raises(InterruptedError):
        rebuild_cache_for_mapping(
            db_session,
            mapping_id=mapping.id,
            tenant_id=project.tenant_id,
            now=utcnow(),
            checkpoint=interrupt,
        )
    db_session.rollback()
    first = db_session.exec(select(EntityTimeSeriesCache)).one()
    first_id, first_updated = first.id, first.updated_at
    result = rebuild_cache_for_mapping(
        db_session,
        mapping_id=mapping.id,
        tenant_id=project.tenant_id,
        now=utcnow(),
        checkpoint=lambda *_: db_session.commit(),
    )
    db_session.commit()
    assert result.rows_written == 1
    assert db_session.get(EntityTimeSeriesCache, first_id).updated_at == first_updated
    assert len(db_session.exec(select(EntityTimeSeriesCache)).all()) == 2

    def unexpected_scan(*args, **kwargs):
        pytest.fail("An unchanged retry must not read object storage")

    monkeypatch.setattr(cache_normalized, "mapped_source", unexpected_scan)
    result = rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    assert result.rows_written == 0
    assert result.matrix_rows_written == 0
    assert result.matrix_rows_reused == result.matrix_rows_checked == 2


@pytest.mark.parametrize("same_id", [False, True])
def test_legacy_cache_checkpoints_and_reuses_fresh_refs(db_session, project, monkeypatch, same_id):
    import uuid

    from backend.modules.ontology.timeseries import cache_read, cache_source

    _, _, coverage, mapping, ref = prepare(db_session, project, monkeypatch)
    # This fixture exercises persisted legacy refs, not normalized read views.
    ref = EntityTimeSeriesPropertyRef(**ref.model_dump())
    db_session.delete(coverage)
    db_session.add(ref)
    db_session.commit()
    monkeypatch.setattr(cache_source, "mapped_source", cache_normalized.mapped_source)
    result = rebuild_cache_for_mapping(
        db_session,
        mapping_id=mapping.id,
        tenant_id=project.tenant_id,
        now=utcnow(),
        checkpoint=lambda *_: db_session.commit(),
    )
    db_session.commit()
    assert result.rows_written == 1
    cache = db_session.exec(select(EntityTimeSeriesCache)).one()
    cache.id = ref.id if same_id else uuid.uuid4()
    db_session.add(cache)
    db_session.commit()
    decoded = []
    original = cache_read._series_from_cache_row

    def decode(row, **kwargs):
        decoded.append(row.id)
        return original(row, **kwargs)

    monkeypatch.setattr(cache_read, "_series_from_cache_row", decode)
    assert load_cached_series(db_session, refs=[ref])[ref.id].values == [3.0, 9.0]
    assert decoded == [cache.id]

    def unexpected_scan(*args, **kwargs):
        pytest.fail("Fresh legacy cache must not rescan the source")

    monkeypatch.setattr(cache_source, "mapped_source", unexpected_scan)
    result = rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    assert result.rows_written == 0


def test_transactional_cache_failure_propagates_and_keeps_parent_writes(
    db_session, project, monkeypatch
):
    from types import SimpleNamespace

    from sqlalchemy import text

    from backend.modules.ontology.tabular_mapping.materialization import batching_finalization

    table, _, _, mapping, _ = prepare(db_session, project, monkeypatch)
    table.display_name = "Parent update survives cache failure"
    db_session.add(table)

    def broken_cache(session, **kwargs):
        session.execute(text("SELECT 1 / 0"))

    monkeypatch.setattr(batching_finalization, "rebuild_cache_for_mapping", broken_cache)
    writer = SimpleNamespace(
        session=db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        validation=SimpleNamespace(aggregation="time_series"),
        _time=lambda _stage, callback: callback(),
    )
    from sqlalchemy.exc import DBAPIError

    with pytest.raises(DBAPIError):
        batching_finalization.build_time_series_cache(writer)
    db_session.commit()
    assert (
        db_session.get(DataTable, table.id).display_name == "Parent update survives cache failure"
    )


def test_materialization_cache_commits_pages_and_propagates_cancellation(
    db_session, project, monkeypatch
):
    import uuid
    from types import SimpleNamespace

    from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
    from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef
    from backend.modules.ontology.projection.materialization_progress import (
        MaterializationCancelled,
    )
    from backend.modules.ontology.tabular_mapping.materialization import batching_finalization

    _, source, coverage, mapping, _ = prepare(db_session, project, monkeypatch)
    second = EntityTimeSeriesSourceRef(
        **{**source.model_dump(), "id": uuid.uuid4(), "identity_filter_key": "second-bucket"}
    )
    coverage.source_count = 2
    db_session.add_all([second, coverage])
    monkeypatch.setattr(cache_normalized, "_SOURCE_PAGE_SIZE", 1)
    events = []

    def progress(stage, completed, total):
        events.append((stage, completed, total))
        if stage == "caching_timeline_values" and completed == 1:
            raise MaterializationCancelled("operator cancelled")

    writer = SimpleNamespace(
        session=db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        validation=SimpleNamespace(aggregation="time_series"),
        run=db_session.get(TabularOntologyMaterializationRun, coverage.materialization_run_id),
        phase_checkpoint=db_session.commit,
        progress_callback=progress,
        _time=lambda _stage, callback: callback(),
    )
    with pytest.raises(MaterializationCancelled):
        batching_finalization.build_time_series_cache(writer)
    db_session.rollback()
    cached = db_session.exec(select(EntityTimeSeriesCache)).one()
    original_id, original_time = cached.id, cached.updated_at
    assert ("caching_timeline_values", 1, 2) in events
    writer.progress_callback = lambda *args: events.append(args)
    batching_finalization.build_time_series_cache(writer)
    db_session.commit()
    assert len(db_session.exec(select(EntityTimeSeriesCache)).all()) == 2
    assert db_session.get(EntityTimeSeriesCache, original_id).updated_at == original_time
    assert ("caching_timeline_values", 2, 2) in events


def test_worker_cache_failure_is_not_reported_as_success(db_session, project, monkeypatch):
    from types import SimpleNamespace

    from sqlalchemy import text

    from backend.modules.ontology.tabular_mapping.materialization import batching_finalization

    table, _, _, mapping, _ = prepare(db_session, project, monkeypatch)
    table.display_name = "Durable parent"
    db_session.add(table)

    def broken_cache(session, **kwargs):
        session.execute(text("SELECT 1 / 0"))

    monkeypatch.setattr(batching_finalization, "rebuild_cache_for_mapping", broken_cache)
    writer = SimpleNamespace(
        session=db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        validation=SimpleNamespace(aggregation="time_series"),
        phase_checkpoint=db_session.commit,
        progress_callback=None,
        _time=lambda _stage, callback: callback(),
    )
    from sqlalchemy.exc import DBAPIError

    with pytest.raises(DBAPIError):
        batching_finalization.build_time_series_cache(writer)
    db_session.rollback()
    assert db_session.get(DataTable, table.id).display_name == "Durable parent"


def test_normalized_property_batches_preserve_every_definition(db_session, project, monkeypatch):
    import uuid

    _, _, coverage, mapping, _ = prepare(db_session, project, monkeypatch)
    definition = db_session.exec(
        select(EntityTimeSeriesPropertyDefinition).where(
            EntityTimeSeriesPropertyDefinition.mapping_id == mapping.id
        )
    ).one()
    names = {definition.property_name}
    for index in range(9):
        name = f"points_{index}"
        names.add(name)
        db_session.add(
            EntityTimeSeriesPropertyDefinition(
                **{**definition.model_dump(), "id": uuid.uuid4(), "property_name": name}
            )
        )
    coverage.definition_count = len(names)
    db_session.add(coverage)
    db_session.commit()
    result = rebuild_cache_for_mapping(
        db_session,
        mapping_id=mapping.id,
        tenant_id=project.tenant_id,
        now=utcnow(),
        checkpoint=lambda *_: db_session.commit(),
    )
    assert result.rows_written == len(names)
    caches = db_session.exec(select(EntityTimeSeriesCache)).all()
    assert {cache.property_name for cache in caches} == names
    assert all(cache.value_number == [3.0, 9.0, 7.0] for cache in caches)
