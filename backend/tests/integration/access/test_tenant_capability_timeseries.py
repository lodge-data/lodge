"""A receipt route reads timeseries through the three indexed probes as it reads any record.

The probes run as their owner and restate the project-read policy by hand, so they
carry the receipt arm too. A person who holds a tenant capability and is a member of
no project gets the tenant's candidates inside a receipt route and nothing outside it.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.tests.integration.tabular.test_timeseries_selective_cohort import _prepare
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401
from backend.tests.support.project_read_world import add_role, add_tenant_grant, add_user
from backend.tests.support.tenant_receipts import reading_as

pytestmark = pytest.mark.integration

CAPABILITY = "tenant.asset.manage"
PROBES = {
    "indexed": (
        "public.lodge_indexed_timeseries_candidates",
        ":project, :tenant, 'score', CAST(:values AS text[]), 257",
    ),
    "wide": (
        "public.lodge_indexed_timeseries_candidates_wide",
        ":project, :tenant, 'score', CAST(:values AS text[]), 25001",
    ),
    "filtered": (
        "public.lodge_filtered_timeseries_candidates",
        ":project, :tenant, 'score', CAST(:values AS text[]), 25001, CAST('{}' AS jsonb)",
    ),
}


def _sources(session: Session, probe: str, project, values: list[str]) -> set[uuid.UUID]:
    function, arguments = PROBES[probe]
    rows = session.execute(
        text(f"SELECT source_ref_id FROM {function}({arguments})"),
        {"project": project.id, "tenant": project.tenant_id, "values": values},
    ).scalars()
    return {row for row in rows if row is not None}


@pytest.mark.parametrize("probe", sorted(PROBES))
def test_a_holder_who_is_a_member_of_nothing_reads_candidates_only_inside_a_receipt_route(
    engine,
    owner_engine,
    access_fixture,
    monkeypatch,
    probe: str,  # noqa: F811
) -> None:
    fixture = access_fixture
    project = SimpleNamespace(id=fixture.project, tenant_id=fixture.tenant)
    with Session(owner_engine) as session:
        source_id, _ = _prepare(session, project, monkeypatch)
        session.commit()
    holder, role = uuid.uuid4(), uuid.uuid4()
    with owner_engine.begin() as connection:
        add_user(connection, holder, fixture.tenant)
        add_role(
            connection, role, fixture.tenant, scope="tenant", capabilities=[CAPABILITY], reads=False
        )
        add_tenant_grant(connection, fixture.tenant, role, user=holder)
    try:
        person = AccessPrincipal("user", str(holder))
        with tenant_scope(fixture.tenant), principal_scope(person):
            with Session(engine) as session:
                assert _sources(session, probe, project, ["selected"]) == set()
                session.rollback()
            with reading_as(holder, CAPABILITY), Session(engine) as session:
                assert _sources(session, probe, project, ["selected"]) == {source_id}
                assert _sources(session, probe, project, ["missing"]) == set()
                session.rollback()
            # Outside the route the person is again a member of nothing.
            with Session(engine) as session:
                assert _sources(session, probe, project, ["selected"]) == set()
                session.rollback()
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM tenant_role_grants WHERE role_id = :r"), {"r": role}
            )
            connection.execute(text("DELETE FROM role_definitions WHERE id = :r"), {"r": role})
            connection.execute(text("DELETE FROM users WHERE id = :u"), {"u": holder})
