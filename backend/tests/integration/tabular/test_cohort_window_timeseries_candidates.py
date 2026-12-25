"""Windowed candidate discovery preserves the indexed probe's access boundary."""

import json
from datetime import datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.tests.integration.tabular import test_filtered_timeseries_candidates as filtered
from backend.tests.integration.tabular import test_indexed_timeseries_candidates as indexed
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = [pytest.mark.integration, pytest.mark.sacred]


def _window(
    session, project, values, limit=257, filters=None, start=None, end=None, *, paged=False
):
    groups = {"score": values} if filters is None else {"score": values, **filters}
    function = (
        "lodge_paged_window_timeseries_candidates"
        if paged
        else "lodge_window_timeseries_candidates"
    )
    rows = session.execute(
        text(
            f"SELECT usable, source_ref_id FROM public.{function}("
            ":project,:tenant,'score',CAST(:values AS text[]),:limit,CAST(:filters AS jsonb),"
            + (":start,:end,NULL)" if paged else ":start,:end)")
        ),
        {
            "project": project.id,
            "tenant": project.tenant_id,
            "values": values,
            "limit": limit,
            "filters": json.dumps(groups),
            "start": start or datetime(2000, 1, 1),
            "end": end or datetime(2100, 1, 1),
        },
    ).all()
    return {row[0] for row in rows}, {row[1] for row in rows if row[1] is not None}


@pytest.fixture(params=[False, True], ids=["window", "paged"])
def candidate_probe(request):
    def probe(*args, **kwargs):
        return _window(*args, **kwargs, paged=request.param)

    return probe


@pytest.mark.parametrize("access_fixture", [None, "legacy"], indirect=True)
@pytest.mark.parametrize(
    "check",
    [
        indexed.test_indexed_candidates_match_visible_rows_and_field_grants,
        indexed.test_indexed_candidates_match_record_grants_and_holds,
    ],
)
def test_window_probe_obeys_field_and_record_rules(
    engine, owner_engine, access_fixture, monkeypatch, check, candidate_probe
):
    monkeypatch.setattr(indexed, "_candidates", candidate_probe)
    check(engine, owner_engine, access_fixture, monkeypatch)


@pytest.mark.parametrize(
    "check",
    [
        indexed.test_policy_changes_disable_probe_and_keep_rls_fallback,
        indexed.test_indexed_candidates_check_the_cache_field_independently_of_source,
        indexed.test_indexed_candidates_are_available_in_read_only_transactions,
        indexed.test_probe_falls_back_if_a_policy_helper_is_renamed,
        indexed.test_probe_falls_back_if_a_policy_column_is_renamed,
    ],
)
def test_window_probe_obeys_policy_guards(
    engine, owner_engine, access_fixture, monkeypatch, check, candidate_probe
):
    monkeypatch.setattr(indexed, "_candidates", candidate_probe)
    check(engine, owner_engine, access_fixture, monkeypatch)


def test_window_probe_checks_each_filtered_field(
    engine, owner_engine, access_fixture, monkeypatch, candidate_probe
):
    monkeypatch.setattr(filtered, "_filtered", candidate_probe)
    filtered.test_filter_cache_field_is_checked_independently_of_source(
        engine, owner_engine, access_fixture, monkeypatch
    )


def test_window_bounds_and_project_scope(
    engine, owner_engine, access_fixture, monkeypatch, candidate_probe
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source, _ = indexed._prepare(session, project, monkeypatch)
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        assert candidate_probe(session, project, ["selected"])[1] == {source}
        assert candidate_probe(
            session, project, ["selected"], start=datetime(2030, 1, 1), end=datetime(2031, 1, 1)
        ) == ({True}, set())
        assert candidate_probe(
            session, project, ["selected"], start=datetime(2031, 1, 1), end=datetime(2030, 1, 1)
        ) == ({False}, set())
    viewer = AccessPrincipal("public_app", f"public-app:{uuid4()}", viewer_project_id=uuid4())
    with tenant_scope(fixture.tenant), principal_scope(viewer), Session(engine) as session:
        assert candidate_probe(session, project, ["selected"])[1] == set()


def test_window_probe_denies_callers_without_timestamp_column_access(
    engine, owner_engine, access_fixture, monkeypatch, candidate_probe
):
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        indexed._prepare(session, project, monkeypatch)
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        role = session.scalar(text("SELECT current_user"))
        assert candidate_probe(session, project, ["selected"])[0] == {True}
    quoted_role = owner_engine.dialect.identifier_preparer.quote(role)
    fields = "source_ref_id, property_name, value_string, tenant_id, entity_id, access_tuple_id"
    with owner_engine.begin() as connection:
        connection.execute(text(f"REVOKE SELECT ON entity_timeseries_cache FROM {quoted_role}"))
        connection.execute(
            text(f"GRANT SELECT ({fields}) ON entity_timeseries_cache TO {quoted_role}")
        )
    try:
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            assert not session.scalar(
                text(
                    "SELECT has_column_privilege(current_user, "
                    "'entity_timeseries_cache', 'observed_at', 'SELECT')"
                )
            )
            assert candidate_probe(session, project, ["selected"]) == ({False}, set())
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text(f"REVOKE SELECT ({fields}) ON entity_timeseries_cache FROM {quoted_role}")
            )
            connection.execute(text(f"GRANT SELECT ON entity_timeseries_cache TO {quoted_role}"))
