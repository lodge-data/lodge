"""System workers use their own bounded candidate lookup without granting it to apps."""

import importlib
import os
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import event, text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.ontology.timeseries import cohort
from backend.modules.ontology.timeseries.cohort_candidate_pages import window_probes
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.tests.integration.tabular import test_filtered_timeseries_candidates as filtered
from backend.tests.integration.tabular import test_indexed_timeseries_candidates as indexed
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.workers import access_context


def test_system_probe_scopes_project_and_tenant_and_rejects_bad_filters(
    owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        indexed._prepare(session, project, monkeypatch)
        sql = text("""SELECT usable, source_ref_id
                      FROM lodge_private.lodge_system_window_timeseries_candidates(
                        :project, :tenant, 'score', ARRAY['selected']::text[], 257,
                        CAST(:filters AS jsonb), timestamp '2023-01-01',
                        timestamp '2023-03-31', NULL)""")
        valid = {
            "project": project.id,
            "tenant": project.tenant_id,
            "filters": '{"score":["selected"]}',
        }
        assert session.execute(sql, {**valid, "project": uuid4()}).all() == [(True, None)]
        assert session.execute(sql, {**valid, "tenant": uuid4()}).all() == [(True, None)]
        assert session.execute(sql, {**valid, "filters": '{"score":"selected"}'}).all() == [
            (False, None)
        ]


def test_private_schema_denial_falls_back_without_exposing_the_function(engine, monkeypatch):
    monkeypatch.setattr(access_context, "system_access_active", lambda: True)
    with Session(engine) as session:
        assert window_probes(session, True) == (True, True, False)


def test_system_probe_bounds_the_filtered_set_not_all_window_sources(
    owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    migration = importlib.import_module("backend.migrations.versions.0822_paged_window_candidates")
    definition = (
        migration._SYSTEM_FUNCTION.replace(
            "CREATE FUNCTION lodge_private.lodge_system_window_timeseries_candidates(",
            "CREATE FUNCTION pg_temp.test_system_window_candidates(",
            1,
        )
        .replace("LIMIT 100001", "LIMIT 257")
        .replace("count(*) > 100000", "count(*) > 256")
    )
    with Session(owner_engine) as session:
        source_id, _ = indexed._prepare(session, project, monkeypatch)
        filtered._many_sources(session, source_id)
        session.execute(
            text("""UPDATE entity_timeseries_cache SET value_string = ARRAY['other']::text[]
                    WHERE property_name = 'zz' AND source_ref_id IN (
                      SELECT id FROM entity_timeseries_source_refs WHERE project_id = :project
                      ORDER BY id LIMIT 100)"""),
            {"project": project.id},
        )
        session.execute(text(definition))
        rows = session.execute(
            text("""SELECT usable, source_ref_id FROM pg_temp.test_system_window_candidates(
                      :project, :tenant, 'score', ARRAY['selected']::text[], 257,
                      '{"score":["selected"],"zz":["narrow"]}'::jsonb,
                      timestamp '2023-01-01', timestamp '2023-03-31', NULL)"""),
            {"project": project.id, "tenant": project.tenant_id},
        ).all()
        assert all(row.usable for row in rows)
        assert len({row.source_ref_id for row in rows}) == 201


def test_system_worker_pages_match_complete_read_and_apps_cannot_call_probe(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source_id, _ = indexed._prepare(session, project, monkeypatch)
        filtered._many_sources(session, source_id)
    with engine.connect() as connection:
        assert not connection.scalar(
            text("SELECT has_schema_privilege(current_user, 'lodge_private', 'USAGE')")
        )

    request = HistorySummaryRequest(
        start=datetime(2023, 1, 1, tzinfo=timezone.utc),
        end=datetime(2023, 3, 31, tzinfo=timezone.utc),
        anchor_property="score",
        group_by=["score", "zz"],
    )
    monkeypatch.setattr(cohort, "_assert_complete_normalized_coverage", lambda *a, **k: None)
    monkeypatch.setattr(cohort, "MAX_COHORT_SOURCES", 256)
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())

    def discover(session, filters=None):
        return cohort.discover_cached_cohort_sources(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            request=request,
            property_names=["score", "zz"],
            group_filters=filters or {"score": ["selected"], "zz": ["narrow"]},
            source_limit=256,
        )

    statements = []

    def capture(_conn, _cursor, statement, _params, _context, _many):
        if (
            "prefilter AS MATERIALIZED" in statement
            or "FROM entity_timeseries_cache anchor" in statement
        ):
            statements.append(statement)

    with (
        principal_scope(None),
        tenant_scope(fixture.tenant),
        access_context.scheduler_access_scope(),
    ):
        with Session(owner_engine) as session:
            monkeypatch.setattr(cohort, "MAX_SELECTIVE_VALUES", 0)
            expected = discover(session)
            monkeypatch.setattr(cohort, "MAX_SELECTIVE_VALUES", 8)
            event.listen(owner_engine, "before_cursor_execute", capture)
            try:
                actual = discover(session)
            finally:
                event.remove(owner_engine, "before_cursor_execute", capture)
            # A broad seed must still apply every filter and page to completion.
            monkeypatch.setattr(cohort, "MAX_SELECTIVE_CANDIDATES", 2)
            calls = []
            original_execute = session.execute

            def capture_filters(statement, params=None, **kwargs):
                if "lodge_system_window_timeseries_candidates" in str(statement):
                    calls.append(params["selective_filters"])
                return original_execute(statement, params, **kwargs)

            monkeypatch.setattr(session, "execute", capture_filters)
            assert discover(session) == expected
            assert "{}" in calls
            monkeypatch.setattr(session, "execute", original_execute)
            monkeypatch.setattr(cohort, "MAX_SELECTIVE_CANDIDATES", 256)
            # A selective filter uses the governed indexed probe, not the broad scan.
            event.listen(owner_engine, "before_cursor_execute", capture)
            try:
                assert discover(session, {"score": ["selected"], "zz": ["missing"]}) == []
            finally:
                event.remove(owner_engine, "before_cursor_execute", capture)
            assert any("lodge_indexed_timeseries_candidates" in sql for sql in statements)
            session.execute(
                text("""UPDATE entity_timeseries_source_refs
                        SET updated_at = now() + interval '1 day'
                        WHERE id IN (SELECT id FROM entity_timeseries_source_refs
                                     WHERE project_id = :project ORDER BY id LIMIT 280)"""),
                {"project": project.id},
            )
            session.commit()
            monkeypatch.setattr(cohort, "MAX_SELECTIVE_VALUES", 0)
            expected_fresh = discover(session)
            monkeypatch.setattr(cohort, "MAX_SELECTIVE_VALUES", 8)
            actual_fresh = discover(session)
            # Keep one matching source and prove the selective index returns it.
            session.execute(
                text("""UPDATE entity_timeseries_cache SET value_string = ARRAY['rare']::text[]
                        WHERE property_name = 'zz' AND source_ref_id = (
                          SELECT source.id FROM entity_timeseries_source_refs source
                          WHERE source.project_id = :project AND source.updated_at <= now()
                          ORDER BY source.id LIMIT 1
                        )"""),
                {"project": project.id},
            )
            session.commit()
            rare = {"score": ["selected"], "zz": ["rare"]}
            monkeypatch.setattr(cohort, "MAX_SELECTIVE_VALUES", 0)
            rare_expected = discover(session, rare)
            monkeypatch.setattr(cohort, "MAX_SELECTIVE_VALUES", 8)
            rare_actual = discover(session, rare)
            assert len(rare_expected) == 1 and rare_actual == rare_expected
    assert len(expected) == 256
    assert actual == expected
    assert any("lodge_system_window_timeseries_candidates" in sql for sql in statements)
    assert all("FROM entity_timeseries_cache anchor" not in sql for sql in statements)
    assert len(expected_fresh) == 21
    assert actual_fresh == expected_fresh
