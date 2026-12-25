"""The wider indexed probe has the same visibility and policy guards as the original."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.tests.integration.tabular import test_indexed_timeseries_candidates as existing
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = [pytest.mark.integration, pytest.mark.sacred]


def _wide(session, project, values, limit=25001):
    rows = session.execute(
        text(
            "SELECT usable, source_ref_id FROM public.lodge_indexed_timeseries_candidates_wide("
            ":project, :tenant, 'score', CAST(:values AS text[]), :limit)"
        ),
        {"project": project.id, "tenant": project.tenant_id, "values": values, "limit": limit},
    ).all()
    return {row[0] for row in rows}, {row[1] for row in rows if row[1] is not None}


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
    session.commit()


@pytest.mark.parametrize("access_fixture", [None, "legacy"], indirect=True)
@pytest.mark.parametrize(
    "check",
    [
        existing.test_indexed_candidates_match_visible_rows_and_field_grants,
        existing.test_indexed_candidates_match_record_grants_and_holds,
    ],
)
def test_wide_probe_obeys_field_and_record_rules(
    engine, owner_engine, access_fixture, monkeypatch, check
):
    monkeypatch.setattr(existing, "_candidates", _wide)
    check(engine, owner_engine, access_fixture, monkeypatch)


@pytest.mark.parametrize(
    "check",
    [
        existing.test_policy_changes_disable_probe_and_keep_rls_fallback,
        existing.test_indexed_candidates_check_the_cache_field_independently_of_source,
        existing.test_indexed_candidates_are_available_in_read_only_transactions,
        existing.test_probe_falls_back_if_a_policy_helper_is_renamed,
        existing.test_probe_falls_back_if_a_policy_column_is_renamed,
    ],
)
def test_wide_probe_obeys_policy_guards(engine, owner_engine, access_fixture, monkeypatch, check):
    monkeypatch.setattr(existing, "_candidates", _wide)
    check(engine, owner_engine, access_fixture, monkeypatch)


def test_wide_probe_rejects_unbounded_arguments(engine, owner_engine, access_fixture, monkeypatch):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source_id, _ = existing._prepare(session, project, monkeypatch)
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        assert _wide(session, project, ["selected"], limit=25001) == ({True}, {source_id})
        for values, limit in (([], 1), (["selected"], 0), (["selected"], 25002), (["x"] * 9, 1)):
            assert _wide(session, project, values, limit) == ({False}, set())


def test_wide_probe_does_not_truncate_above_old_limit(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source_id, _ = existing._prepare(session, project, monkeypatch)
        _many_sources(session, source_id)
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        usable, candidates = _wide(session, project, ["selected"])
        assert usable == {True}
        assert candidates == existing._visible(session, project, ["selected"])
        assert len(candidates) == 301
        assert len(_wide(session, project, ["selected"], limit=257)[1]) == 257


def test_wide_probe_fails_closed_without_underlying_select(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        existing._prepare(session, project, monkeypatch)
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        role = session.scalar(text("SELECT current_user"))
    quoted_role = owner_engine.dialect.identifier_preparer.quote(role)
    with owner_engine.begin() as connection:
        connection.execute(text(f"REVOKE SELECT ON entity_timeseries_cache FROM {quoted_role}"))
    try:
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            assert _wide(session, project, ["selected"]) == ({False}, set())
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text(f"GRANT SELECT ON entity_timeseries_cache TO {quoted_role}"))
