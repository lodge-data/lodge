"""A grouped anchor uses the same governed cache row as the time window."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import event
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.ontology.timeseries import cohort
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.tests.integration.tabular.test_timeseries_selective_cohort import _add_position_cache, _prepare
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = [pytest.mark.integration, pytest.mark.sacred]


@pytest.mark.parametrize("anchor_filtered", [False, True])
def test_anchor_group_reuses_the_governed_row_without_changing_results(
    engine, owner_engine, access_fixture, monkeypatch, anchor_filtered
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source, _ = _prepare(session, project, monkeypatch)
        _add_position_cache(session, source)
    request = HistorySummaryRequest(
        start=datetime(2023, 1, 1, tzinfo=timezone.utc),
        end=datetime(2023, 3, 31, tzinfo=timezone.utc),
        anchor_property="score",
        group_by=["score", "position"],
    )
    filters = {"position": ["guard"]}
    if anchor_filtered:
        filters["score"] = ["selected"]
    monkeypatch.setattr(cohort, "_assert_complete_normalized_coverage", lambda *a, **k: None)

    def discover(session):
        return cohort.discover_cached_cohort_sources(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            request=request,
            property_names=["score", "position"],
            group_filters=filters,
        )

    statements = []

    def capture(_connection, _cursor, statement, _parameters, _context, _executemany):
        if "prefilter AS MATERIALIZED" in statement:
            statements.append(statement)

    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        monkeypatch.setattr(cohort, "MAX_SELECTIVE_VALUES", 0)
        reference = discover(session)
        monkeypatch.setattr(cohort, "MAX_SELECTIVE_VALUES", 8)
        event.listen(engine, "before_cursor_execute", capture)
        try:
            actual = discover(session)
        finally:
            event.remove(engine, "before_cursor_execute", capture)
    assert [row.source_ref_id for row in actual] == [source]
    assert actual == reference
    assert len(statements) == 1
    if anchor_filtered:
        assert "anchor.value_string && CAST(%(group_values_1)s AS text[])" in statements[0]
        assert "JOIN entity_timeseries_cache cohort_group_1" not in statements[0]
    else:
        assert "anchor.value_string &&" not in statements[0]
        assert "JOIN entity_timeseries_cache cohort_group_0" in statements[0]
