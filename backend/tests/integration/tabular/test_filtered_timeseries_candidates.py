"""Filtered candidates retain the reviewed access boundary for every field."""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.tabular import test_indexed_timeseries_candidates as existing
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = [pytest.mark.integration, pytest.mark.sacred]


def _filtered(session, project, values, limit=25001, filters=None):
    rows = session.execute(
        text(
            "SELECT usable, source_ref_id FROM public.lodge_filtered_timeseries_candidates("
            ":project,:tenant,'score',CAST(:values AS text[]),:limit,CAST(:filters AS jsonb))"
        ),
        {
            "project": project.id,
            "tenant": project.tenant_id,
            "values": values,
            "limit": limit,
            "filters": json.dumps(filters if filters is not None else {}),
        },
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


@pytest.mark.parametrize("access_fixture", [None, "legacy"], indirect=True)
@pytest.mark.parametrize(
    "check",
    [
        existing.test_indexed_candidates_match_visible_rows_and_field_grants,
        existing.test_indexed_candidates_match_record_grants_and_holds,
    ],
)
def test_filtered_probe_obeys_field_and_record_rules(
    engine, owner_engine, access_fixture, monkeypatch, check
):
    monkeypatch.setattr(existing, "_candidates", _filtered)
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
def test_filtered_probe_obeys_policy_guards(
    engine, owner_engine, access_fixture, monkeypatch, check
):
    monkeypatch.setattr(existing, "_candidates", _filtered)
    check(engine, owner_engine, access_fixture, monkeypatch)


def test_filtered_candidates_intersect_without_truncation_and_respect_field_rules(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source_id, entity_id = existing._prepare(session, project, monkeypatch)
        _many_sources(session, source_id)
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        usable, ids = _filtered(session, project, ["selected"], filters={"zz": ["narrow"]})
        assert usable == {True}
        assert ids == existing._visible(session, project, ["selected"])
        assert len(ids) == 301
        assert _filtered(session, project, ["selected"], filters={"zz": ["missing"]}) == (
            {True},
            set(),
        )
    for kind in ("guest", "public_app", "service_account"):
        principal = AccessPrincipal(kind, str(uuid4()))
        with tenant_scope(fixture.tenant), principal_scope(principal), Session(engine) as session:
            visible = set(
                session.execute(
                    text(
                        "SELECT anchor.source_ref_id FROM entity_timeseries_cache anchor "
                        "JOIN entity_timeseries_source_refs source "
                        "ON source.id=anchor.source_ref_id "
                        "JOIN entity_timeseries_cache matched ON matched.source_ref_id=source.id "
                        "WHERE source.project_id=:project AND anchor.property_name='score' "
                        "AND anchor.value_string && ARRAY['selected']::text[] "
                        "AND matched.property_name='zz' "
                        "AND matched.value_string && ARRAY['narrow']::text[]"
                    ),
                    {"project": project.id},
                ).scalars()
            )
            assert _filtered(session, project, ["selected"], filters={"zz": ["narrow"]}) == (
                {True},
                visible,
            )
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE entity_timeseries_cache SET value_string = ARRAY['other']::text[] "
                "WHERE entity_id=:entity AND property_name='zz' AND source_ref_id <> :source"
            ),
            {"entity": entity_id, "source": source_id},
        )
        session.commit()
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        assert _filtered(session, project, ["selected"], filters={"zz": ["narrow"]}) == (
            {True},
            {source_id},
        )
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
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        assert _filtered(session, project, ["selected"], filters={"zz": ["narrow"]}) == (
            {True},
            set(),
        )


def test_filtered_candidates_fail_closed_on_invalid_filters(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        existing._prepare(session, project, monkeypatch)
    bad = [
        [],
        {"zz": 1},
        {"zz": []},
        {"zz": [1]},
        {"zz": [None]},
        {"zz": [["nested"]]},
        {"zz": ["x"] * 2501},
        {str(i): ["x"] for i in range(5)},
    ]
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        for filters in bad:
            assert _filtered(session, project, ["selected"], filters=filters) == ({False}, set())


def test_filter_cache_field_is_checked_independently_of_source(
    engine, owner_engine, access_fixture, monkeypatch
):
    from backend.tests.integration.tabular.test_timeseries_selective_cohort import _add_position_cache

    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source_id, _ = existing._prepare(session, project, monkeypatch)
        _, protected_entity = existing._prepare(session, project, monkeypatch)
        _add_position_cache(session, source_id)
        session.execute(
            text(
                "UPDATE entity_timeseries_cache SET entity_id=:entity "
                "WHERE source_ref_id=:source AND property_name='position'"
            ),
            {"entity": protected_entity, "source": source_id},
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
                "entity": protected_entity,
                "rule": uuid4(),
                "requirement": requirement,
            },
        )
        session.commit()

    def reference(session):
        return set(
            session.execute(
                text(
                    "SELECT anchor.source_ref_id FROM entity_timeseries_cache anchor "
                    "JOIN entity_timeseries_source_refs source ON source.id=anchor.source_ref_id "
                    "JOIN entity_timeseries_cache matched ON matched.source_ref_id=source.id "
                    "WHERE source.project_id=:project AND anchor.property_name='score' "
                    "AND anchor.value_string && ARRAY['selected']::text[] "
                    "AND matched.property_name='position' "
                    "AND matched.value_string && ARRAY['guard']::text[]"
                ),
                {"project": project.id},
            ).scalars()
        )

    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        assert source_id in existing._visible(session, project, ["selected"])
        assert (
            _filtered(session, project, ["selected"], filters={"position": ["guard"]})
            == ({True}, reference(session))
            == ({True}, set())
        )
    from backend.tests.integration.access.test_access_field_sources import _grant

    _grant(owner_engine, fixture, fixture.first)
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        assert (
            _filtered(session, project, ["selected"], filters={"position": ["guard"]})
            == ({True}, reference(session))
            == ({True}, {source_id})
        )
    with Session(owner_engine) as session:
        second_requirement = intern_requirements(
            session,
            project.id,
            AccessRequirements(
                frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.second}))})
            ),
        )
        session.execute(
            text(
                "UPDATE entity_timeseries_cache SET own_access_tuple_id=:requirement "
                "WHERE source_ref_id=:source AND property_name='position'"
            ),
            {"source": source_id, "requirement": second_requirement},
        )
        session.commit()
        stored = session.scalar(
            text(
                "SELECT access_tuple_id FROM entity_timeseries_cache "
                "WHERE source_ref_id=:source AND property_name='position'"
            ),
            {"source": source_id},
        )
        assert stored == second_requirement
        visible = session.scalar(
            text(
                "SELECT count(*) FROM principal_visible_tuples "
                "WHERE tuple_id=:tuple AND principal_id=:principal"
            ),
            {"tuple": second_requirement, "principal": fixture.principal.principal_id},
        )
        assert visible == 0
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        expected = reference(session)
        actual = _filtered(session, project, ["selected"], filters={"position": ["guard"]})
        assert actual == ({True}, expected)
        assert expected == set()
    _grant(owner_engine, fixture, fixture.first, fixture.second)
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        assert (
            _filtered(session, project, ["selected"], filters={"position": ["guard"]})
            == ({True}, reference(session))
            == ({True}, {source_id})
        )
