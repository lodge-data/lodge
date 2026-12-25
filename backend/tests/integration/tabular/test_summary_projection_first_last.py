"""Reduced matrix projections preserve the full query's observable results."""

from datetime import datetime

import pytest
from sqlalchemy import event
from sqlalchemy.exc import DBAPIError

from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import EntityTimeSeriesSourceCache
from backend.modules.ontology.timeseries import cohort_execution
from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
from backend.modules.ontology.timeseries.cohort import CohortSource, summarize_cached_cohort
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_cache_storage import project_value_fields
from backend.modules.ontology.timeseries.summary_index import build_summary_index
from backend.modules.ontology.timeseries.summary_transitions import render_summary_transitions
from backend.tests.integration.tabular.test_normalized_timeseries_cache import prepare

pytestmark = pytest.mark.integration


def _request():
    return HistorySummaryRequest.model_validate(
        {
            "start": "2023-01-01T00:00:00Z",
            "end": "2023-03-31T00:00:00Z",
            "anchor_property": "score",
            "group_by": ["score"],
            "timestamp_mode": "none",
            "include_source_refs": False,
            "value_fields": ["first", "last"],
            "windows": [
                {"key": "one", "start": "2023-01-01T00:00:00Z", "end": "2023-01-31T00:00:00Z"},
                {"key": "two", "start": "2023-03-01T00:00:00Z", "end": "2023-03-31T00:00:00Z"},
            ],
            "projection": {
                "measures": ["entity_count", "group_change_count"],
                "transitions": {
                    "dimension": "score",
                    "sequence": {"start": "sequence", "end": "sequence"},
                    "values": ["sequence", "label", "flag", "recorded"],
                    "rows": "all",
                },
            },
        }
    )


def test_first_last_projection_matches_full_query_and_transition_results(
    db_session, project, monkeypatch
):
    _, source, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    matrix = db_session.get(EntityTimeSeriesSourceCache, (source.id, "played_at"))
    assert matrix is not None
    matrix.property_names = [*matrix.property_names, "sequence", "label", "flag", "recorded"]
    matrix.value_types = [*matrix.value_types, "number", "string", "boolean", "datetime"]
    empty = [None, None, None]
    matrix.value_number = [*matrix.value_number, [2.0, 8.0, None], empty, empty, empty]
    matrix.value_string = [*matrix.value_string, empty, ["A", "B", None], empty, empty]
    matrix.value_boolean = [*matrix.value_boolean, empty, empty, [True, False, None], empty]
    matrix.value_datetime = [
        *matrix.value_datetime,
        empty,
        empty,
        empty,
        [datetime(2023, 1, 2), datetime(2023, 3, 2), None],
    ]
    db_session.add(matrix)
    db_session.commit()
    request = _request()
    args = {
        "sources": [CohortSource(source.id, ref.entity_id, ref.entity_id)],
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "property_names": ["score", "sequence", "label", "flag", "recorded"],
        "request": request,
        "group_filters": {},
    }
    with monkeypatch.context() as patch:
        patch.setattr(
            cohort_execution,
            "SOURCE_MATRIX_FIRST_LAST_COHORT_SUMMARY_QUERY",
            cohort_execution.SOURCE_MATRIX_COHORT_SUMMARY_QUERY,
        )
        full = summarize_cached_cohort(db_session, **args)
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
        reduced = summarize_cached_cohort(db_session, **args)
    finally:
        event.remove(bind, "before_cursor_execute", capture)
    assert project_value_fields(
        reduced[ref.entity_id], request.value_fields
    ) == project_value_fields(full[ref.entity_id], request.value_fields)
    expected = build_summary_index(full, request)
    actual = build_summary_index(reduced, request)
    assert actual == expected
    members = [
        window["members"][0][1:3] for window in actual["owners"][str(ref.entity_id)].values()
    ]
    assert members == [
        [2.0, 2.0],
        [8.0, 8.0],
    ]
    assert render_summary_transitions(actual, request, {ref.entity_id: "Name"}) == (
        render_summary_transitions(expected, request, {ref.entity_id: "Name"})
    )
    assert len(statements) == 1
    assert "AS first_value" in statements[0] and "AS last_value" in statements[0]
    assert "AS value_count" not in statements[0]


def test_first_last_projection_keeps_numeric_overflow_error(db_session, project, monkeypatch):
    _, source, _, mapping, ref = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    matrix = db_session.get(EntityTimeSeriesSourceCache, (source.id, "played_at"))
    assert matrix is not None
    matrix.value_number = [[1e308, 1e308, 0.0]]
    db_session.add(matrix)
    db_session.commit()
    request = _request().model_copy(update={"windows": []})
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
