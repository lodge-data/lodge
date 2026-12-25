"""Unfiltered worker pages remain complete, governed, and safe during rollout."""

import importlib
import os
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import event, text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.ontology.timeseries import cohort
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.tests.integration.tabular import test_filtered_timeseries_candidates as filtered
from backend.tests.integration.tabular import test_indexed_timeseries_candidates as indexed
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.isolated_reader_fixtures import (
    db_session as db_session,
)
from backend.tests.support.isolated_reader_fixtures import (
    engine as engine,
)
from backend.tests.support.isolated_reader_fixtures import (
    owner_engine as owner_engine,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_template as reader_database_template,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_url as reader_database_url,
)
from backend.workers import access_context


@pytest.mark.parametrize("system", [False, True], ids=["governed", "worker"])
@pytest.mark.parametrize("wide_filter", [False, True], ids=["unfiltered", "wide-filter"])
def test_unfiltered_pages_match_complete_read_and_skip_stale_sources(
    engine, owner_engine, access_fixture, monkeypatch, system, wide_filter
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source_id, _ = indexed._prepare(session, project, monkeypatch)
        filtered._many_sources(session, source_id)
    request = HistorySummaryRequest(
        start=datetime(2023, 1, 1, tzinfo=timezone.utc),
        end=datetime(2023, 3, 31, tzinfo=timezone.utc),
        anchor_property="score",
        group_by=["score"] if wide_filter else [],
    )
    groups = {"score": ["selected", *[f"other-{i}" for i in range(8)]]} if wide_filter else {}
    monkeypatch.setattr(cohort, "_assert_complete_normalized_coverage", lambda *a, **k: None)
    monkeypatch.setattr(cohort, "MAX_COHORT_SOURCES", 256)
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    probes = cohort.window_probes
    chosen_engine = owner_engine if system else engine
    statements = []

    def capture(_conn, _cursor, statement, _params, _context, _many):
        if (
            "prefilter AS MATERIALIZED" in statement
            or "FROM entity_timeseries_cache anchor" in statement
        ):
            statements.append(statement)

    def discover(session, **page):
        return cohort.discover_cached_cohort_sources(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            request=request,
            property_names=["score"],
            group_filters=groups,
            source_limit=256,
            **page,
        )

    from contextlib import nullcontext

    scope = access_context.scheduler_access_scope() if system else nullcontext()
    principal = None if system else fixture.principal
    with (
        tenant_scope(fixture.tenant),
        principal_scope(principal),
        scope,
        Session(chosen_engine) as session,
    ):
        monkeypatch.setattr(cohort, "window_probes", lambda *_: (False, False, False))
        expected = discover(session)
        monkeypatch.setattr(cohort, "window_probes", probes)
        event.listen(chosen_engine, "before_cursor_execute", capture)
        try:
            actual = discover(session)
            remainder = discover(session, source_id_after=actual[-1].source_ref_id)
        finally:
            event.remove(chosen_engine, "before_cursor_execute", capture)
        assert len(expected) == 256
        assert actual == expected and len(remainder) == 45
        function = (
            "lodge_system_window_timeseries_candidates"
            if system
            else "lodge_paged_window_timeseries_candidates"
        )
        assert all(function in statement for statement in statements)
        assert all(
            "FROM entity_timeseries_cache anchor" not in statement for statement in statements
        )
        with owner_engine.begin() as connection:
            connection.execute(
                text("""UPDATE entity_timeseries_source_refs
                SET updated_at = now() + interval '1 day'
                WHERE id IN (SELECT id FROM entity_timeseries_source_refs
                             WHERE project_id = :project ORDER BY id LIMIT 280)"""),
                {"project": project.id},
            )
        monkeypatch.setattr(cohort, "window_probes", lambda *_: (False, False, False))
        expected_fresh = discover(session)
        monkeypatch.setattr(cohort, "window_probes", probes)
        actual_fresh = discover(session)
        assert len(expected_fresh) == 21 and actual_fresh == expected_fresh


@pytest.mark.parametrize("system", [False, True], ids=["governed", "worker"])
def test_unfiltered_probe_from_previous_release_falls_back_without_losing_rows(
    engine, owner_engine, access_fixture, monkeypatch, system
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    old = importlib.import_module("backend.migrations.versions.0822_paged_window_candidates")
    definition = (
        old._SYSTEM_FUNCTION.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
        if system
        else old._definition()
    )
    function = (
        "lodge_private.lodge_system_window_timeseries_candidates"
        if system
        else "public.lodge_paged_window_timeseries_candidates"
    )
    with owner_engine.begin() as connection:
        current = connection.scalar(
            text("SELECT pg_get_functiondef(CAST(:name AS regproc))"), {"name": function}
        )
        connection.execute(text(definition))
    try:
        with Session(owner_engine) as session:
            source_id, _ = indexed._prepare(session, project, monkeypatch)
        monkeypatch.setattr(cohort, "_assert_complete_normalized_coverage", lambda *a, **k: None)
        monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
        request = HistorySummaryRequest(
            start=datetime(2023, 1, 1, tzinfo=timezone.utc),
            end=datetime(2023, 3, 31, tzinfo=timezone.utc),
            anchor_property="score",
        )
        from contextlib import nullcontext

        scope = access_context.scheduler_access_scope() if system else nullcontext()
        with (
            tenant_scope(fixture.tenant),
            principal_scope(None if system else fixture.principal),
            scope,
            Session(owner_engine if system else engine) as session,
        ):
            sources = cohort.discover_cached_cohort_sources(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                request=request,
                property_names=["score"],
                group_filters={},
                source_limit=cohort.MAX_COHORT_SOURCES,
            )
        assert [source.source_ref_id for source in sources] == [source_id]
    finally:
        with owner_engine.begin() as connection:
            connection.exec_driver_sql(current.replace("%", "%%"))


@pytest.mark.parametrize("access_fixture", [None, "legacy"], indirect=True)
@pytest.mark.parametrize(
    "check",
    [
        indexed.test_indexed_candidates_match_visible_rows_and_field_grants,
        indexed.test_indexed_candidates_match_record_grants_and_holds,
        indexed.test_policy_changes_disable_probe_and_keep_rls_fallback,
    ],
)
def test_empty_seed_values_preserve_access_guards(
    engine, owner_engine, access_fixture, monkeypatch, check
):
    from backend.tests.integration.tabular.test_cohort_window_timeseries_candidates import _window

    def candidate(session, project, values):
        return _window(session, project, [], filters={"score": values}, paged=True)

    monkeypatch.setattr(indexed, "_candidates", candidate)
    check(engine, owner_engine, access_fixture, monkeypatch)
