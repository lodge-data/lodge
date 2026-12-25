"""Batched candidate authorization remains equivalent to row security."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.tabular import test_filtered_timeseries_candidates as filtered
from backend.tests.integration.tabular import test_indexed_timeseries_candidates as existing
from backend.tests.integration.tabular.test_timeseries_selective_cohort import _add_position_cache
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = [pytest.mark.integration, pytest.mark.sacred]


def test_batch_pairs_hidden_properties_with_their_own_entity(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        first, _ = existing._prepare(session, project, monkeypatch)
        second, _ = existing._prepare(session, project, monkeypatch)
        _, protected = existing._prepare(session, project, monkeypatch)
        _add_position_cache(session, first)
        _add_position_cache(session, second)
        session.execute(
            text(
                "UPDATE entity_timeseries_cache SET entity_id=:entity "
                "WHERE source_ref_id=:source AND property_name='position'"
            ),
            {"entity": protected, "source": first},
        )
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
                "VALUES (:project,'entity',:entity,'position',:rule,:requirement)"
            ),
            {
                "project": project.id,
                "entity": protected,
                "rule": uuid4(),
                "requirement": requirement,
            },
        )
        session.commit()
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        reference = set(
            session.execute(
                text("""
            SELECT anchor.source_ref_id FROM entity_timeseries_cache anchor
            JOIN entity_timeseries_source_refs source ON source.id=anchor.source_ref_id
            JOIN entity_timeseries_cache matched ON matched.source_ref_id=source.id
            WHERE source.project_id=:project AND anchor.property_name='score'
              AND anchor.value_string && ARRAY['selected']::text[]
              AND matched.property_name='position'
              AND matched.value_string && ARRAY['guard']::text[]
        """),
                {"project": project.id},
            ).scalars()
        )
        assert reference == {second}
        assert filtered._filtered(
            session, project, ["selected"], filters={"position": ["guard"]}
        ) == ({True}, reference)


@pytest.mark.parametrize("bound", ["seed", "filter"])
def test_candidate_overflow_returns_unavailable_without_truncation(
    engine, owner_engine, access_fixture, monkeypatch, bound
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source, _ = existing._prepare(session, project, monkeypatch)
        filtered._many_sources(session, source)
    # Start from the live probe, not the revision that first wrote it: later revisions
    # patched it (project-read sources, the reviewed digest of the hidden-property
    # helper), and the restore below must put back exactly what was live.
    with owner_engine.connect() as conn:
        definition = conn.scalar(
            text(
                "SELECT pg_get_functiondef('public.lodge_filtered_timeseries_candidates("
                "uuid,uuid,text,text[],integer,jsonb)'::regprocedure)"
            )
        )
    if bound == "seed":
        reduced = definition.replace("LIMIT 100001", "LIMIT 3", 1).replace(
            "count(*) > 100000 FROM seed_raw", "count(*) > 2 FROM seed_raw"
        )
    else:
        reduced = definition.replace("          LIMIT 100001", "          LIMIT 3", 1).replace(
            "HAVING count(*) > 100000", "HAVING count(*) > 2"
        )
    assert reduced != definition
    try:
        with owner_engine.begin() as conn:
            conn.execute(text(reduced))
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            assert filtered._filtered(
                session, project, ["selected"], filters={"zz": ["narrow"]}
            ) == ({False}, set())
    finally:
        with owner_engine.begin() as conn:
            conn.execute(text(definition))


def test_multiple_filters_intersect_every_authorized_source(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source, _ = existing._prepare(session, project, monkeypatch)
        filtered._many_sources(session, source)
        session.execute(
            text("""
            INSERT INTO entity_timeseries_cache
              (id, tenant_id, created_at, updated_at, ref_id, entity_id, mapping_id, property_name,
               value_type, observed_at, value_number, value_string, value_boolean, value_datetime,
               source_transaction_id, source_ref_id, definition_fingerprint)
            SELECT gen_random_uuid(), cache.tenant_id, cache.created_at, cache.updated_at, NULL,
                   cache.entity_id, cache.mapping_id, names.name, cache.value_type,
                   cache.observed_at,
                   cache.value_number, ARRAY['x']::text[], cache.value_boolean,
                   cache.value_datetime,
                   cache.source_transaction_id, cache.source_ref_id, cache.definition_fingerprint
            FROM entity_timeseries_cache cache
            JOIN entity_timeseries_source_refs source ON source.id=cache.source_ref_id
            CROSS JOIN (VALUES ('aa'),('bb')) names(name)
            WHERE source.project_id=:project AND cache.property_name='zz'
        """),
            {"project": project.id},
        )
        session.execute(
            text("""
            UPDATE entity_timeseries_cache SET value_string=ARRAY['other']::text[]
            WHERE property_name='bb' AND source_ref_id IN (
              SELECT cache.source_ref_id FROM entity_timeseries_cache cache
              JOIN entity_timeseries_source_refs source ON source.id=cache.source_ref_id
              WHERE source.project_id=:project AND cache.property_name='bb'
              ORDER BY cache.source_ref_id LIMIT 150)
        """),
            {"project": project.id},
        )
        session.commit()
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        expected = set(
            session.execute(
                text("""
            SELECT anchor.source_ref_id FROM entity_timeseries_cache anchor
            JOIN entity_timeseries_source_refs source ON source.id=anchor.source_ref_id
            JOIN entity_timeseries_cache a ON a.source_ref_id=anchor.source_ref_id
            JOIN entity_timeseries_cache b ON b.source_ref_id=anchor.source_ref_id
            JOIN entity_timeseries_cache c ON c.source_ref_id=anchor.source_ref_id
            WHERE source.project_id=:project AND anchor.property_name='score'
              AND anchor.value_string && ARRAY['selected']::text[]
              AND a.property_name='zz' AND a.value_string && ARRAY['narrow']::text[]
              AND b.property_name='aa' AND b.value_string && ARRAY['x']::text[]
              AND c.property_name='bb' AND c.value_string && ARRAY['x']::text[]
        """),
                {"project": project.id},
            ).scalars()
        )
        assert len(expected) == 151
        assert filtered._filtered(
            session,
            project,
            ["selected"],
            filters={"zz": ["narrow", *[f"other-{i}" for i in range(8)]], "aa": ["x"], "bb": ["x"]},
        ) == ({True}, expected)


def test_changed_field_helper_disables_batched_probe(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        existing._prepare(session, project, monkeypatch)
    with owner_engine.connect() as conn:
        original = conn.scalar(
            text(
                "SELECT pg_get_functiondef("
                "'public.lodge_hidden_properties(text,uuid[])'::regprocedure)"
            )
        )
    changed = original.replace(
        "SELECT DISTINCT requested.id,r.property_name", "SELECT requested.id,r.property_name"
    )
    assert changed != original
    try:
        with owner_engine.begin() as conn:
            conn.execute(text(changed))
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            assert filtered._filtered(session, project, ["selected"]) == ({False}, set())
    finally:
        with owner_engine.begin() as conn:
            conn.execute(text(original))


def test_missing_helper_privilege_fails_closed(engine, owner_engine, access_fixture, monkeypatch):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        existing._prepare(session, project, monkeypatch)
    with Session(engine) as session:
        role = session.scalar(text("SELECT current_user"))
    quoted_role = owner_engine.dialect.identifier_preparer.quote(role)
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                "REVOKE EXECUTE ON FUNCTION public.lodge_hidden_properties(text,uuid[]) "
                f"FROM {quoted_role}"
            )
        )
    try:
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            assert filtered._filtered(session, project, ["selected"]) == ({False}, set())
    finally:
        with owner_engine.begin() as conn:
            conn.execute(
                text(
                    "GRANT EXECUTE ON FUNCTION public.lodge_hidden_properties(text,uuid[]) "
                    f"TO {quoted_role}"
                )
            )
