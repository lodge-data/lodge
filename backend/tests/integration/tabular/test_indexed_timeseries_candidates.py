"""The indexed candidate probe never grants more visibility than RLS."""

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.contributions import (
    Contribution,
    replace_source_contributions,
)
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.access.test_access_field_sources import _grant
from backend.tests.integration.tabular.test_timeseries_selective_cohort import _discover, _prepare
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def test_candidate_limit_counts_distinct_sources(owner_engine):
    # One cache row per source and property makes the bounded index probe safe.
    with owner_engine.connect() as connection:
        index = connection.execute(
            text(
                "SELECT indisunique, indisvalid, pg_get_indexdef(indexrelid) "
                "FROM pg_index WHERE indexrelid = "
                "to_regclass('public.ix_entity_timeseries_cache_source')"
            )
        ).one()
    assert index.indisunique and index.indisvalid
    assert "(source_ref_id, property_name)" in index.pg_get_indexdef
    assert " WHERE " not in index.pg_get_indexdef


def _candidates(session, project, values, limit=257):
    rows = session.execute(
        text(
            "SELECT usable, source_ref_id FROM public.lodge_indexed_timeseries_candidates("
            ":project, :tenant, 'score', CAST(:values AS text[]), :limit)"
        ),
        {"project": project.id, "tenant": project.tenant_id, "values": values, "limit": limit},
    ).all()
    return {row[0] for row in rows}, {row[1] for row in rows if row[1] is not None}


def _visible(session, project, values):
    return set(
        session.execute(
            text(
                "SELECT cache.source_ref_id FROM entity_timeseries_cache cache "
                "JOIN entity_timeseries_source_refs source ON source.id=cache.source_ref_id "
                "WHERE source.project_id=:project "
                "AND source.tenant_id IS NOT DISTINCT FROM CAST(:tenant AS uuid) "
                "AND cache.property_name='score' AND cache.value_string IS NOT NULL "
                "AND cache.value_string && CAST(:values AS text[])"
            ),
            {"project": project.id, "tenant": project.tenant_id, "values": values},
        ).scalars()
    )


@pytest.mark.parametrize("access_fixture", [None, "legacy"], indirect=True)
def test_indexed_candidates_match_visible_rows_and_field_grants(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source_id, entity_id = _prepare(session, project, monkeypatch)
        requirement = intern_requirements(
            session,
            project.id,
            AccessRequirements(
                frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.first}))})
            ),
        )
        session.commit()

    def check(values, expected):
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            usable, candidates = _candidates(session, project, values)
            assert usable == {True}
            assert candidates == _visible(session, project, values) == expected

    check(["selected"], {source_id})
    check(["missing", "selected"], {source_id})
    check(["missing"], set())
    for kind in ("guest", "public_app", "service_account"):
        principal = AccessPrincipal(kind, str(uuid.uuid4()))
        with tenant_scope(fixture.tenant), principal_scope(principal), Session(engine) as session:
            assert _candidates(session, project, ["selected"]) == (
                {True},
                _visible(session, project, ["selected"]),
            )
    with Session(owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO lodge_private.property_rule_contributions "
                "(project_id,target_kind,target_id,property_name,rule_id,tuple_id) "
                "VALUES (:project,'entity',:entity,'score',:rule,:requirement)"
            ),
            {
                "project": project.id,
                "entity": entity_id,
                "rule": uuid.uuid4(),
                "requirement": requirement,
            },
        )
        session.commit()
    check(["selected"], set())
    _grant(owner_engine, fixture, fixture.first)
    check(["selected"], {source_id})
    # A different hidden field hides the source row even when the queried
    # field itself is readable. The source policy must not be skipped.
    with Session(owner_engine) as session:
        other_requirement = intern_requirements(
            session,
            project.id,
            AccessRequirements(
                frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.second}))})
            ),
        )
        session.execute(
            text(
                "INSERT INTO lodge_private.property_rule_contributions "
                "(project_id,target_kind,target_id,property_name,rule_id,tuple_id) "
                "VALUES (:project,'entity',:entity,'other',:rule,:requirement)"
            ),
            {
                "project": project.id,
                "entity": entity_id,
                "rule": uuid.uuid4(),
                "requirement": other_requirement,
            },
        )
        session.commit()
    check(["selected"], set())
    _grant(owner_engine, fixture, fixture.first, fixture.second)
    check(["selected"], {source_id})
    with tenant_scope(uuid.uuid4()), principal_scope(fixture.principal), Session(engine) as session:
        assert _candidates(session, project, ["selected"])[1] == set()
    with tenant_scope(fixture.tenant), principal_scope(None), Session(engine) as session:
        assert _candidates(session, project, ["selected"]) == ({False}, set())
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(owner_engine) as session,
    ):
        assert _candidates(session, project, ["selected"]) == ({False}, set())


def test_policy_changes_disable_probe_and_keep_rls_fallback(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        _prepare(session, project, monkeypatch)
    monkeypatch.setattr(
        "backend.modules.ontology.timeseries.cohort._assert_complete_normalized_coverage",
        lambda *args, **kwargs: None,
    )
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "CREATE POLICY indexed_probe_test_deny ON entity_timeseries_source_refs "
                "AS RESTRICTIVE FOR SELECT USING (false)"
            )
        )
    try:
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            assert _candidates(session, project, ["selected"]) == ({False}, set())
            assert _discover(session, project, ["selected"]) == []
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DROP POLICY indexed_probe_test_deny ON entity_timeseries_source_refs")
            )


@pytest.mark.parametrize("access_fixture", [None, "legacy"], indirect=True)
def test_indexed_candidates_match_record_grants_and_holds(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source_id, entity_id = _prepare(session, project, monkeypatch)
        requirement = AccessRequirements(
            frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.first}))})
        )
        replace_source_contributions(
            session,
            project.id,
            source_kind="direct",
            source_id=uuid.uuid4(),
            contributions=[Contribution(AssetKind.ENTITY, entity_id, requirement)],
        )
        session.commit()

    def check(expected):
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            visible = _visible(session, project, ["selected"])
            assert _candidates(session, project, ["selected"]) == ({True}, visible)
            assert visible == expected

    check(set())
    _grant(owner_engine, fixture, fixture.first)
    check({source_id})
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO lodge_private.access_record_holds "
                "(project_id,target_kind,target_id,source_kind) "
                "VALUES (:project,'entity',:entity,'maintenance')"
            ),
            {"project": project.id, "entity": entity_id},
        )
    check(set())
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM lodge_private.access_record_holds "
                "WHERE project_id=:project AND target_id=:entity AND source_kind='maintenance'"
            ),
            {"project": project.id, "entity": entity_id},
        )
    check({source_id})
    _grant(owner_engine, fixture)
    check(set())


def test_probe_rejects_missing_privileges_and_unbounded_arguments(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        _prepare(session, project, monkeypatch)
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        role = session.scalar(text("SELECT current_user"))
        assert _candidates(session, project, []) == ({False}, set())
        assert _candidates(session, project, ["selected"], limit=0) == ({False}, set())
        assert _candidates(session, project, ["selected"], limit=258) == ({False}, set())
    quoted_role = owner_engine.dialect.identifier_preparer.quote(role)
    with owner_engine.begin() as connection:
        connection.execute(text(f"REVOKE SELECT ON entity_timeseries_cache FROM {quoted_role}"))
    try:
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            assert _candidates(session, project, ["selected"]) == ({False}, set())
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text(f"GRANT SELECT ON entity_timeseries_cache TO {quoted_role}"))


def test_indexed_candidates_check_the_cache_field_independently_of_source(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        first_source, _ = _prepare(session, project, monkeypatch)
        second_source, protected_entity = _prepare(session, project, monkeypatch)
        requirement = intern_requirements(
            session,
            project.id,
            AccessRequirements(
                frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.first}))})
            ),
        )
        session.execute(
            text(
                "UPDATE entity_timeseries_cache SET entity_id=:entity WHERE source_ref_id=:source"
            ),
            {"entity": protected_entity, "source": first_source},
        )
        session.execute(
            text(
                "INSERT INTO lodge_private.property_rule_contributions "
                "(project_id,target_kind,target_id,property_name,rule_id,tuple_id) "
                "VALUES (:project,'entity',:entity,'score',:rule,:requirement)"
            ),
            {
                "project": project.id,
                "entity": protected_entity,
                "rule": uuid.uuid4(),
                "requirement": requirement,
            },
        )
        session.commit()
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        assert _candidates(session, project, ["selected"]) == ({True}, set())
        assert _visible(session, project, ["selected"]) == set()
    _grant(owner_engine, fixture, fixture.first)
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        assert _candidates(session, project, ["selected"]) == (
            {True},
            {first_source, second_source},
        )
        assert _visible(session, project, ["selected"]) == {first_source, second_source}


def test_indexed_candidates_are_available_in_read_only_transactions(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source_id, _ = _prepare(session, project, monkeypatch)
    read_only_engine = engine.execution_options(postgresql_readonly=True)
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(read_only_engine) as session,
    ):
        assert session.scalar(text("SHOW transaction_read_only")) == "on"
        assert _candidates(session, project, ["selected"]) == ({True}, {source_id})
        assert _visible(session, project, ["selected"]) == {source_id}


def test_probe_falls_back_if_a_policy_helper_is_renamed(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        _prepare(session, project, monkeypatch)
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "ALTER FUNCTION public.lodge_property_hidden_entities() "
                "RENAME TO indexed_probe_renamed_hidden_entities"
            )
        )
    try:
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            assert _candidates(session, project, ["selected"]) == ({False}, set())
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text(
                    "ALTER FUNCTION public.indexed_probe_renamed_hidden_entities() "
                    "RENAME TO lodge_property_hidden_entities"
                )
            )


def test_probe_falls_back_if_a_policy_column_is_renamed(
    engine, owner_engine, access_fixture, monkeypatch
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        _prepare(session, project, monkeypatch)
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE principal_visible_tuples "
                "RENAME COLUMN principal_id TO indexed_probe_principal_id"
            )
        )
    try:
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            assert _candidates(session, project, ["selected"]) == ({False}, set())
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE principal_visible_tuples "
                    "RENAME COLUMN indexed_probe_principal_id TO principal_id"
                )
            )
