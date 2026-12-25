"""Wide selective discovery remains complete and governed."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.ontology.timeseries import cohort
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.tabular.test_timeseries_selective_cohort import _prepare
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = [pytest.mark.integration, pytest.mark.sacred]


def _many_sources(session, source_id):
    prefix = uuid4().hex
    session.execute(
        text("""
        WITH copies AS (
          INSERT INTO entity_timeseries_source_refs
            (id, tenant_id, project_id, project_branch_id, entity_id, mapping_id, datatable_id,
             definition_fingerprint, identity_filter_key, identity_filter, created_at, updated_at)
          SELECT gen_random_uuid(), tenant_id, project_id, project_branch_id, entity_id, mapping_id,
                 datatable_id, definition_fingerprint, :prefix || n::text, identity_filter,
                 created_at, updated_at
          FROM entity_timeseries_source_refs CROSS JOIN generate_series(1, 300) n
          WHERE id = :source_id
          RETURNING id
        )
        INSERT INTO entity_timeseries_cache
          (id, tenant_id, created_at, updated_at, ref_id, entity_id, mapping_id, property_name,
           value_type, observed_at, value_number, value_string, value_boolean, value_datetime,
           source_transaction_id, source_ref_id, definition_fingerprint)
        SELECT gen_random_uuid(), original.tenant_id, original.created_at, original.updated_at,
               NULL, original.entity_id, original.mapping_id, original.property_name,
               original.value_type, original.observed_at, original.value_number,
               original.value_string, original.value_boolean, original.value_datetime,
               original.source_transaction_id, copies.id, original.definition_fingerprint
        FROM copies CROSS JOIN entity_timeseries_cache original
        WHERE original.source_ref_id = :source_id AND original.property_name = 'score'
        """),
        {"source_id": source_id, "prefix": prefix},
    )
    session.execute(
        text("""
        INSERT INTO entity_timeseries_cache
          (id, tenant_id, created_at, updated_at, ref_id, entity_id, mapping_id, property_name,
           value_type, observed_at, value_number, value_string, value_boolean, value_datetime,
           source_transaction_id, source_ref_id, definition_fingerprint)
        SELECT gen_random_uuid(), cache.tenant_id, cache.created_at, cache.updated_at, NULL,
               cache.entity_id, cache.mapping_id, 'zz', cache.value_type, cache.observed_at,
               cache.value_number, ARRAY['narrow']::text[], cache.value_boolean,
               cache.value_datetime,
               cache.source_transaction_id, cache.source_ref_id, cache.definition_fingerprint
        FROM entity_timeseries_cache cache
        JOIN entity_timeseries_source_refs source ON source.id = cache.source_ref_id
        WHERE cache.property_name = 'score'
          AND (source.identity_filter_key LIKE :prefix || '%' OR source.id = :source_id)
        """),
        {"source_id": source_id, "prefix": prefix},
    )
    session.commit()


def test_wide_candidates_match_the_complete_rls_fallback(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source_id, entity_id = _prepare(session, project, monkeypatch)
        _many_sources(session, source_id)

    request = HistorySummaryRequest(
        start=datetime(2023, 1, 1, tzinfo=timezone.utc),
        end=datetime(2023, 3, 31, tzinfo=timezone.utc),
        anchor_property="score",
        group_by=["score", "zz"],
    )
    filters = {"score": ["selected", *[f"other-{i}" for i in range(8)]], "zz": ["narrow"]}
    # The synthetic second cache property isolates source discovery; the
    # separate coverage tests exercise the published-definition guard.
    monkeypatch.setattr(cohort, "_assert_complete_normalized_coverage", lambda *a, **k: None)

    def discover(session, **page):
        return cohort.discover_cached_cohort_sources(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            request=request,
            property_names=["score", "zz"],
            group_filters=filters,
            **page,
        )

    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        monkeypatch.setattr(cohort, "MAX_SELECTIVE_VALUES", 0)
        reference = discover(session)
        monkeypatch.setattr(cohort, "MAX_SELECTIVE_VALUES", 8)
        statements = []
        fallbacks = []

        def capture(_conn, _cursor, statement, _parameters, _context, _many):
            if "prefilter AS MATERIALIZED" in statement:
                statements.append(statement)
            if "FROM entity_timeseries_cache anchor" in statement:
                fallbacks.append(statement)

        event.listen(engine, "before_cursor_execute", capture)
        try:
            result = discover(session)
        finally:
            event.remove(engine, "before_cursor_execute", capture)
    assert len(reference) == 301
    assert result == reference
    assert len(statements) == 1
    assert "lodge_filtered_timeseries_candidates" in statements[0]
    assert not fallbacks

    # Projection workers use bounded keyset pages and must get the same full
    # ordered source set without reverting to the expensive full scan.
    statements.clear()
    fallbacks.clear()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            first = discover(session, source_limit=300)
            rest = discover(session, source_limit=300, source_id_after=first[-1].source_ref_id)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert first + rest == reference
    assert len(first) == 300 and len(rest) == 1
    assert len(statements) == 2
    assert all("lodge_filtered_timeseries_candidates" in sql for sql in statements)
    assert not fallbacks

    statements.clear()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            small = discover(session, source_limit=1)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert small == reference[:1]
    assert len(statements) == 1
    assert "lodge_indexed_timeseries_candidates(" in statements[0]

    # A policy change disables the SECURITY DEFINER probe. Its RLS fallback
    # keeps the small bound and must then run the complete query on overflow.
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "CREATE POLICY wide_probe_test_allow ON entity_timeseries_source_refs "
                "AS RESTRICTIVE FOR SELECT USING (true)"
            )
        )
    fallbacks.clear()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            assert discover(session) == reference
    finally:
        event.remove(engine, "before_cursor_execute", capture)
        with owner_engine.begin() as connection:
            connection.execute(
                text("DROP POLICY wide_probe_test_allow ON entity_timeseries_source_refs")
            )
    assert len(fallbacks) == 1

    # Force a wider probe overflow while only one final source matches. The
    # complete fallback must return that source rather than the bounded prefix.
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE entity_timeseries_source_refs SET definition_fingerprint = 'stale' "
                "WHERE entity_id = :entity AND id <> :source"
            ),
            {"entity": entity_id, "source": source_id},
        )
        session.commit()
    monkeypatch.setattr(cohort, "MAX_COHORT_SOURCES", 256)
    fallbacks.clear()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            overflow_result = discover(session)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert [row.source_ref_id for row in overflow_result] == [source_id]
    assert len(fallbacks) == 1

    # A private grouping field must disappear from both the wide path and
    # the full RLS reference, even when every source shares its owner.
    with Session(owner_engine) as session:
        requirement = intern_requirements(
            session,
            project.id,
            AccessRequirements(
                frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.first}))})
            ),
        )
        session.execute(
            text(
                "INSERT INTO lodge_private.property_rule_contributions "
                "(project_id,target_kind,target_id,property_name,rule_id,tuple_id) "
                "VALUES (:project,'entity',:entity,'zz',:rule,:requirement)"
            ),
            {
                "project": project.id,
                "entity": entity_id,
                "rule": uuid4(),
                "requirement": requirement,
            },
        )
        session.commit()
    monkeypatch.setattr(cohort, "MAX_COHORT_SOURCES", 25000)
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        assert discover(session) == []
        monkeypatch.setattr(cohort, "MAX_SELECTIVE_VALUES", 0)
        assert discover(session) == []
