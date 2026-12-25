"""Worker-page cohort discovery stays complete through rollout and overflow."""

import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import event, text
from sqlmodel import Session

import backend.modules.ontology.timeseries.cohort as cohort
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.tests.integration.tabular import test_filtered_timeseries_candidates as filtered
from backend.tests.integration.tabular import test_indexed_timeseries_candidates as indexed
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize("chunk_size", [0, -1])
def test_invalid_chunk_size_cannot_silently_drop_sources(chunk_size):
    with pytest.raises(ValueError, match="chunk size must be positive"):
        cohort.summarize_cached_cohort(
            SimpleNamespace(),
            sources=[],
            project_id=uuid.uuid4(),
            tenant_id=None,
            property_names=["score"],
            request=HistorySummaryRequest(
                start=datetime(2023, 1, 1, tzinfo=timezone.utc),
                end=datetime(2023, 3, 31, tzinfo=timezone.utc),
                anchor_property="score",
            ),
            group_filters={},
            chunk_size=chunk_size,
        )


def test_window_candidates_match_complete_discovery_and_overflow_fallback(
    engine, owner_engine, access_fixture, monkeypatch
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
        group_by=["score", "zz"],
    )
    filters = {"score": ["selected"], "zz": ["narrow"]}
    monkeypatch.setattr(cohort, "_assert_complete_normalized_coverage", lambda *a, **k: None)

    def discover(session, *, filters_override=None, **page):
        return cohort.discover_cached_cohort_sources(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            request=request,
            property_names=["score", "zz"],
            group_filters=filters if filters_override is None else filters_override,
            **page,
        )

    statements = []
    parameters = []

    def capture(_conn, _cursor, statement, query_parameters, _context, _many):
        if (
            "prefilter AS MATERIALIZED" in statement
            or "FROM entity_timeseries_cache anchor" in statement
        ):
            statements.append(statement)
            parameters.append(query_parameters)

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
            result = discover(session, source_limit=cohort.MAX_COHORT_SOURCES)
            rest = discover(
                session,
                source_limit=cohort.MAX_COHORT_SOURCES,
                source_id_after=result[150].source_ref_id,
            )
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert len(reference) == 301
        assert result == reference and rest == reference[151:]
        assert len(statements) == 2
        assert all("lodge_paged_window_timeseries_candidates" in sql for sql in statements)
        assert all(json.loads(params["selective_filters"]) == filters for params in parameters)

        # Smaller worker pages still use the existing wide-filter probe, whose
        # seed already applies the selected field and must not receive it twice.
        legacy_filters = {
            "score": ["selected", *[f"other-{i}" for i in range(8)]],
            "zz": ["narrow"],
        }
        statements.clear()
        parameters.clear()
        event.listen(engine, "before_cursor_execute", capture)
        try:
            legacy = discover(session, source_limit=300, filters_override=legacy_filters)
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert legacy == reference[:300]
        assert len(statements) == 1 and "lodge_filtered_timeseries_candidates" in statements[0]
        assert json.loads(parameters[0]["selective_filters"]) == {"score": legacy_filters["score"]}

        monkeypatch.setattr(cohort, "MAX_COHORT_SOURCES", 256)
        statements.clear()
        event.listen(engine, "before_cursor_execute", capture)
        try:
            overflow = discover(session, source_limit=256)
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert overflow == reference[:256]
        assert all("FROM entity_timeseries_cache anchor" not in sql for sql in statements)

        # Candidates can be visible yet stale. The worker must advance past a
        # candidate page that does not yield enough usable source rows.
        with owner_engine.begin() as connection:
            connection.execute(
                text("""UPDATE entity_timeseries_source_refs
                        SET updated_at = now() + interval '1 day'
                        WHERE id IN (SELECT id FROM entity_timeseries_source_refs
                                     WHERE project_id = :project ORDER BY id LIMIT 280)"""),
                {"project": project.id},
            )
        monkeypatch.setattr(cohort, "MAX_SELECTIVE_VALUES", 0)
        fresh_reference = discover(session, source_limit=256)
        monkeypatch.setattr(cohort, "MAX_SELECTIVE_VALUES", 8)
        statements.clear()
        event.listen(engine, "before_cursor_execute", capture)
        try:
            paged = discover(session, source_limit=256)
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert len(fresh_reference) == 21
        assert paged == fresh_reference
        assert len(statements) == 2
        assert all("FROM entity_timeseries_cache anchor" not in sql for sql in statements)


@pytest.mark.parametrize(
    "unavailable", ["missing", "permission", "paged_missing", "paged_permission"]
)
def test_worker_page_falls_back_when_the_window_probe_is_unavailable(
    engine, owner_engine, access_fixture, monkeypatch, unavailable
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source_id, _ = indexed._prepare(session, project, monkeypatch)
    request = HistorySummaryRequest(
        start=datetime(2023, 1, 1, tzinfo=timezone.utc),
        end=datetime(2023, 3, 31, tzinfo=timezone.utc),
        anchor_property="score",
        group_by=["score"],
    )
    monkeypatch.setattr(cohort, "_assert_complete_normalized_coverage", lambda *a, **k: None)
    paged = unavailable.startswith("paged_")
    name = (
        "lodge_paged_window_timeseries_candidates"
        if paged
        else "lodge_window_timeseries_candidates"
    )
    signature = (
        f"public.{name}("
        "uuid,uuid,text,text[],integer,jsonb,"
        "timestamp without time zone,timestamp without time zone" + (",uuid)" if paged else ")")
    )
    with engine.connect() as connection:
        role = connection.scalar(text("SELECT current_user"))
    quoted_role = owner_engine.dialect.identifier_preparer.quote(role)
    with owner_engine.begin() as connection:
        if unavailable.endswith("missing"):
            connection.execute(
                text(f"ALTER FUNCTION {signature} RENAME TO lodge_window_probe_offline")
            )
        else:
            connection.execute(text(f"REVOKE EXECUTE ON FUNCTION {signature} FROM {quoted_role}"))
    try:
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            assert not session.scalar(
                text(
                    "SELECT coalesce(has_function_privilege(current_user, "
                    "to_regprocedure(:signature), 'EXECUTE'), false)"
                ),
                {"signature": signature},
            )
            sources = cohort.discover_cached_cohort_sources(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                request=request,
                property_names=["score"],
                group_filters={"score": ["selected"]},
                source_limit=cohort.MAX_COHORT_SOURCES,
            )
            assert [source.source_ref_id for source in sources] == [source_id]
    finally:
        with owner_engine.begin() as connection:
            if unavailable.endswith("missing"):
                connection.execute(
                    text(
                        "ALTER FUNCTION public.lodge_window_probe_offline("
                        "uuid,uuid,text,text[],integer,jsonb,"
                        "timestamp without time zone,timestamp without time zone"
                        + (",uuid) " if paged else ") ")
                        + f"RENAME TO {name}"
                    )
                )
            else:
                connection.execute(text(f"GRANT EXECUTE ON FUNCTION {signature} TO {quoted_role}"))
