"""Source-matrix cache correctness, isolation, and execution-budget coverage."""

import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pyarrow as pa
import pytest
from sqlalchemy import event
from sqlalchemy.exc import DBAPIError
from sqlmodel import select

from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import (
    EntityTimeSeriesCache,
    EntityTimeSeriesSourceCache,
)
from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesPropertyDefinition
from backend.modules.ontology.timeseries import cache_normalized, cohort_execution
from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
from backend.modules.ontology.timeseries.cohort import CohortSource, summarize_cached_cohort
from backend.modules.ontology.timeseries.cohort_queries import (
    UNIQUE_SOURCE_COHORT_SUMMARY_QUERY,
)
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest, HistorySummaryWindow
from backend.modules.ontology.timeseries.summary_cache_storage import project_value_fields
from tests.integration.tabular.test_normalized_timeseries_cache import prepare

pytestmark = pytest.mark.integration


def _request() -> HistorySummaryRequest:
    return HistorySummaryRequest(
        start=datetime(2023, 1, 1, tzinfo=timezone.utc),
        end=datetime(2023, 3, 31, tzinfo=timezone.utc),
        anchor_property="score",
    )


def test_normalized_source_copy_builds_aligned_matrix(db_session, project, monkeypatch):
    table, source, _, mapping, _ = prepare(db_session, project, monkeypatch)
    result = rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()

    matrix = db_session.get(EntityTimeSeriesSourceCache, (source.id, "played_at"))

    assert matrix is not None
    assert matrix.source_transaction_id == table.live_transaction_id
    assert matrix.property_names == ["score"]
    assert matrix.value_types == ["number"]
    assert matrix.observed_at == [datetime(2023, 1, 1), datetime(2023, 3, 1), None]
    assert matrix.value_number == [[3.0, 9.0, 7.0]]
    assert matrix.value_string == [[None, None, None]]
    assert result.matrix_rows_written == result.matrix_rows_checked == 1
    assert result.matrix_rows_reused == 0


def test_cached_cohort_reads_matrix_without_property_rows(db_session, project, monkeypatch):
    _, source, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.delete(db_session.get(EntityTimeSeriesCache, ref.id))
    db_session.commit()

    summaries = summarize_cached_cohort(
        db_session,
        sources=[CohortSource(source.id, ref.entity_id, ref.entity_id)],
        project_id=project.id,
        tenant_id=project.tenant_id,
        property_names=["score"],
        request=_request(),
        group_filters={},
    )

    assert summaries[ref.entity_id][0]["values"]["score"]["sum"] == 12.0


def test_cached_cohort_falls_back_when_matrix_is_absent(db_session, project, monkeypatch):
    _, source, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    matrix = db_session.get(EntityTimeSeriesSourceCache, (source.id, "played_at"))
    assert matrix is not None
    db_session.delete(matrix)
    db_session.commit()

    summaries = summarize_cached_cohort(
        db_session,
        sources=[CohortSource(source.id, ref.entity_id, ref.entity_id)],
        project_id=project.id,
        tenant_id=project.tenant_id,
        property_names=["score"],
        request=_request(),
        group_filters={},
    )

    assert summaries[ref.entity_id][0]["values"]["score"]["sum"] == 12.0


def test_cached_cohort_matrix_preserves_string_groups(db_session, project, monkeypatch):
    table, source, coverage, mapping, ref = prepare(db_session, project, monkeypatch)
    table.columns = [*table.columns, {"name": "team", "type": "TEXT"}]
    definition = db_session.exec(
        select(EntityTimeSeriesPropertyDefinition).where(
            EntityTimeSeriesPropertyDefinition.mapping_id == mapping.id,
        )
    ).one()
    db_session.add(
        EntityTimeSeriesPropertyDefinition(
            project_id=project.id,
            tenant_id=project.tenant_id,
            mapping_id=mapping.id,
            definition_fingerprint=definition.definition_fingerprint,
            property_name="team",
            value_column="team",
            timestamp_column="played_at",
            value_type="string",
            shadow="latest",
        )
    )
    coverage.definition_count = 2
    db_session.add_all([table, coverage])
    db_session.commit()
    arrow = pa.table(
        {
            "playerid": [1, 1],
            "played_at": [datetime(2023, 3, 1), datetime(2023, 1, 1)],
            "points": [9.0, 3.0],
            "team": ["Gold", "Gold"],
        }
    )

    @contextmanager
    def mapped(*_args, **_kwargs):
        yield arrow

    monkeypatch.setattr(cache_normalized, "mapped_source", mapped)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()

    request = _request()
    request.group_by = ["team"]
    summaries = summarize_cached_cohort(
        db_session,
        sources=[CohortSource(source.id, ref.entity_id, ref.entity_id)],
        project_id=project.id,
        tenant_id=project.tenant_id,
        property_names=["score", "team"],
        request=request,
        group_filters={},
    )

    assert summaries[ref.entity_id][0]["group"] == {"team": "Gold"}
    assert summaries[ref.entity_id][0]["values"]["score"]["sum"] == 12.0
    assert summaries[ref.entity_id][0]["values"]["team"]["last"] == "Gold"


def test_cached_cohort_matrix_preserves_typed_null_cells_and_ignores_nonfinite_numbers(
    db_session, project, monkeypatch
):
    table, source, coverage, mapping, ref = prepare(db_session, project, monkeypatch)
    table.columns = [
        *table.columns,
        {"name": "team", "type": "TEXT"},
        {"name": "active", "type": "BOOLEAN"},
        {"name": "recorded", "type": "TIMESTAMP"},
    ]
    definition = db_session.exec(
        select(EntityTimeSeriesPropertyDefinition).where(
            EntityTimeSeriesPropertyDefinition.mapping_id == mapping.id,
        )
    ).one()
    additions = [
        ("team", "team", "string"),
        ("active", "active", "boolean"),
        ("recorded", "recorded", "datetime"),
    ]
    for property_name, value_column, value_type in additions:
        db_session.add(
            EntityTimeSeriesPropertyDefinition(
                project_id=project.id,
                tenant_id=project.tenant_id,
                mapping_id=mapping.id,
                definition_fingerprint=definition.definition_fingerprint,
                property_name=property_name,
                value_column=value_column,
                timestamp_column="played_at",
                value_type=value_type,
                shadow="latest",
            )
        )
    coverage.definition_count = 4
    db_session.add_all([table, coverage])
    db_session.commit()
    arrow = pa.table(
        {
            "playerid": [1, 1, 1],
            "played_at": [
                datetime(2023, 1, 1),
                datetime(2023, 2, 1),
                datetime(2023, 3, 1),
            ],
            "points": [3.0, float("inf"), None],
            "team": ["Gold", None, "Gold"],
            "active": [True, None, False],
            "recorded": [datetime(2023, 1, 2), None, datetime(2023, 3, 2)],
        }
    )

    @contextmanager
    def mapped(*_args, **_kwargs):
        yield arrow

    monkeypatch.setattr(cache_normalized, "mapped_source", mapped)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()

    summaries = summarize_cached_cohort(
        db_session,
        sources=[CohortSource(source.id, ref.entity_id, ref.entity_id)],
        project_id=project.id,
        tenant_id=project.tenant_id,
        property_names=["score", "team", "active", "recorded"],
        request=_request(),
        group_filters={},
    )

    values = summaries[ref.entity_id][0]["values"]
    assert summaries[ref.entity_id][0]["observation_count"] == 1
    assert values["score"]["sum"] == 3.0
    assert values["team"]["last"] == "Gold"
    assert values["active"]["last"] is True
    assert values["recorded"]["last"].startswith("2023-01-02")

    statements = []

    def capture(_connection, _cursor, statement, _parameters, _context, _executemany):
        if (
            "JOIN entity_timeseries_source_cache matrix" in statement
            and "property_stats" in statement
        ):
            statements.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        last_only = summarize_cached_cohort(
            db_session,
            sources=[CohortSource(source.id, ref.entity_id, ref.entity_id)],
            project_id=project.id,
            tenant_id=project.tenant_id,
            property_names=["score", "team", "active", "recorded"],
            request=_request().model_copy(
                update={"value_fields": ["last"], "include_source_refs": False}
            ),
            group_filters={},
        )
    finally:
        event.remove(bind, "before_cursor_execute", capture)
    assert project_value_fields(last_only[ref.entity_id], ["last"]) == project_value_fields(
        summaries[ref.entity_id], ["last"]
    )
    assert len(statements) == 1
    assert "AS first_value" not in statements[0]
    assert "AS value_count" not in statements[0]

    windows = [
        HistorySummaryWindow(
            key="early",
            start=datetime(2023, 1, 1, tzinfo=timezone.utc),
            end=datetime(2023, 1, 31, tzinfo=timezone.utc),
        ),
        HistorySummaryWindow(
            key="late",
            start=datetime(2023, 2, 1, tzinfo=timezone.utc),
            end=datetime(2023, 3, 31, tzinfo=timezone.utc),
        ),
    ]
    window_request = _request().model_copy(
        update={
            "anchor_property": "team",
            "group_by": ["team"],
            "windows": windows,
            "timestamp_mode": "bounds",
            "include_source_refs": False,
        }
    )
    options = {
        "sources": [CohortSource(source.id, ref.entity_id, ref.entity_id)],
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "property_names": ["score", "team", "active", "recorded"],
        "group_filters": {},
    }
    full_windows = summarize_cached_cohort(db_session, request=window_request, **options)
    slim_windows = summarize_cached_cohort(
        db_session, request=window_request.model_copy(update={"value_fields": ["last"]}), **options
    )
    assert [row["window"] for row in full_windows[ref.entity_id]] == ["early", "late"]
    assert project_value_fields(slim_windows[ref.entity_id], ["last"]) == project_value_fields(
        full_windows[ref.entity_id], ["last"]
    )


def test_cohort_execution_returns_without_opening_workers_when_there_are_no_jobs(db_session):
    assert (
        cohort_execution.execute_cohort_jobs(
            db_session,
            jobs=[],
            project_id=uuid.uuid4(),
            tenant_id=uuid.uuid4(),
            property_names=["score"],
            request=object(),
            max_workers=4,
        )
        == []
    )


def test_cohort_execution_reuses_request_session_for_one_job(db_session, monkeypatch):
    source = CohortSource(uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
    sessions = []

    def capture(session, **_kwargs):
        sessions.append(session)
        return [{"group": {}}]

    monkeypatch.setattr(cohort_execution, "query_cohort_rows", capture)
    rows = cohort_execution.execute_cohort_jobs(
        db_session,
        jobs=[(UNIQUE_SOURCE_COHORT_SUMMARY_QUERY, [source])],
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        property_names=["score"],
        request=object(),
        max_workers=4,
    )

    assert rows == [{"group": {}}]
    assert sessions == [db_session]


def test_cohort_execution_runs_serially_when_pool_has_no_child_session_budget(
    db_session, monkeypatch
):
    sources = [CohortSource(uuid.uuid4(), uuid.uuid4(), uuid.uuid4()) for _ in range(2)]
    sessions = []

    def capture(session, *, sources, **_kwargs):
        sessions.append(session)
        return [{"owner": str(sources[0].owner_id)}]

    monkeypatch.setattr(cohort_execution, "_child_session_slot_count", lambda _session: 0)
    monkeypatch.setattr(cohort_execution, "query_cohort_rows", capture)
    rows = cohort_execution.execute_cohort_jobs(
        db_session,
        jobs=[(UNIQUE_SOURCE_COHORT_SUMMARY_QUERY, [source]) for source in sources],
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        property_names=["score"],
        request=object(),
        max_workers=4,
    )

    assert rows == [{"owner": str(source.owner_id)} for source in sources]
    assert sessions == [db_session, db_session]


@pytest.mark.parametrize("change", ["source_transaction", "source_definition", "source_updated"])
def test_cached_cohort_does_not_serve_a_stale_matrix(db_session, project, monkeypatch, change):
    table, source, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    if change == "source_transaction":
        table.live_transaction_id = None
        db_session.add(table)
    else:
        if change == "source_definition":
            source.definition_fingerprint = "changed"
        else:
            source.updated_at = utcnow() + timedelta(seconds=1)
        db_session.add(source)
    db_session.commit()

    summaries = summarize_cached_cohort(
        db_session,
        sources=[CohortSource(source.id, ref.entity_id, ref.entity_id)],
        project_id=project.id,
        tenant_id=project.tenant_id,
        property_names=["score"],
        request=_request(),
        group_filters={},
    )

    assert summaries == {}


@pytest.mark.parametrize("scope", ["project", "tenant"])
def test_cached_cohort_matrix_enforces_project_and_tenant_scope(
    db_session, project, monkeypatch, scope
):
    _, source, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    db_session.commit()

    summaries = summarize_cached_cohort(
        db_session,
        sources=[CohortSource(source.id, ref.entity_id, ref.entity_id)],
        project_id=uuid.uuid4() if scope == "project" else project.id,
        tenant_id=uuid.uuid4() if scope == "tenant" else project.tenant_id,
        property_names=["score"],
        request=_request(),
        group_filters={},
    )

    assert summaries == {}


def test_last_only_matrix_keeps_numeric_overflow_error(db_session, project, monkeypatch):
    _, source, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    matrix = db_session.get(EntityTimeSeriesSourceCache, (source.id, "played_at"))
    assert matrix is not None
    matrix.value_number = [[1e308, 1e308, 0.0]]
    db_session.add(matrix)
    db_session.commit()
    for fields in (None, ["last"]):
        request = _request().model_copy(
            update={"value_fields": fields, "include_source_refs": False}
        )
        with pytest.raises(DBAPIError) as error:
            summarize_cached_cohort(
                db_session,
                sources=[CohortSource(source.id, ref.entity_id, ref.entity_id)],
                project_id=project.id,
                tenant_id=project.tenant_id,
                property_names=["score"],
                request=request,
                group_filters={},
            )
        assert error.value.orig.pgcode == "22003"
        db_session.rollback()
