"""The owner-side bundle probe answers readers only, and only with bundle ids.

``lodge_bundles_holding_relationships`` exists because array containment cannot
drive the GIN index under row-level security. It bypasses the bundle policies
to probe the index, so it must never answer for a project the caller cannot
read, nor across organizations.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.tests.integration.access.test_bundled_relationship_access import Source, _entity
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration

_PROBE = text(
    "SELECT held FROM lodge_bundles_holding_relationships(:p, :t, CAST(:ids AS uuid[])) AS held"
)


def _probe(engine, tenant, principal, project, ids) -> set[uuid.UUID]:
    with tenant_scope(tenant), principal_scope(principal), Session(engine) as session:
        return set(
            session.scalars(_PROBE, {"p": project, "t": tenant, "ids": [str(i) for i in ids]})
        )


def test_probe_returns_the_holding_bundles_to_a_reader_only(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        team = _entity(f, "team", "Team")
        athlete = _entity(f, "athlete", "Athlete")
        session.add_all([team, athlete])
        session.flush()
        held, absent = uuid.uuid4(), uuid.uuid4()
        Source(session, f).bundle(session, team.id, [(held, athlete.id)])
        session.commit()
        bundle_ids = set(
            session.scalars(
                text(
                    "SELECT bundle_id FROM tabular_relationship_bundles "
                    "WHERE project_id=:p AND relationship_ids @> ARRAY[CAST(:r AS uuid)]"
                ),
                {"p": f.project, "r": held},
            )
        )
    assert len(bundle_ids) == 1

    assert _probe(engine, f.tenant, f.principal, f.project, [held, absent]) == bundle_ids
    assert _probe(engine, f.tenant, f.principal, f.project, [absent]) == set()
    stranger = AccessPrincipal("user", str(uuid.uuid4()))
    assert _probe(engine, f.tenant, stranger, f.project, [held]) == set()
    assert _probe(engine, uuid.uuid4(), f.principal, f.project, [held]) == set()
    assert _probe(engine, f.tenant, None, f.project, [held]) == set()
