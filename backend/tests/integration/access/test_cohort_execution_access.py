"""Parallel cohort reads retain the caller's database access boundary."""

import uuid
from threading import BoundedSemaphore

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.db.statement_budget import statement_budget
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.timeseries import cohort_execution
from backend.modules.ontology.timeseries.cohort import CohortSource
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.permissions.disclosure import is_public_disclosure, public_disclosure
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def test_parallel_cohort_sessions_preserve_tenant_principal_branch_and_row_security(
    engine, owner_engine, access_fixture: AccessFixture, monkeypatch
):
    fixture = access_fixture
    with Session(owner_engine) as session:
        open_entity = Entity(
            project_id=fixture.project,
            tenant_id=fixture.tenant,
            entity_type="Player",
            canonical_name="Open",
        )
        hidden_entity = Entity(
            project_id=fixture.project,
            tenant_id=fixture.tenant,
            entity_type="Player",
            canonical_name="Protected",
        )
        session.add_all([open_entity, hidden_entity])
        session.flush()
        hidden_requirement = intern_requirements(
            session,
            fixture.project,
            AccessRequirements(
                frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.first}))})
            ),
        )
        session.execute(
            text("UPDATE entities SET own_access_tuple_id=:requirement WHERE id=:id"),
            {"requirement": hidden_requirement, "id": hidden_entity.id},
        )
        open_id, hidden_id = open_entity.id, hidden_entity.id
        session.commit()

    sources = [
        CohortSource(uuid.uuid4(), entity_id, entity_id) for entity_id in (open_id, hidden_id)
    ]
    branch_id = uuid.uuid4()
    monkeypatch.setattr(cohort_execution, "_child_session_slot_count", lambda _session: 2)
    monkeypatch.setattr(cohort_execution, "_child_session_slots", lambda *_: BoundedSemaphore(2))

    def read(worker_session, *, sources, project_id, **_kwargs):
        settings = worker_session.execute(
            text(
                "SELECT current_setting('lodge.tenant_id', true), "
                "current_setting('lodge.principal_id', true), "
                "extract(epoch from current_setting('statement_timeout')::interval) * 1000"
            )
        ).one()
        visible = (
            worker_session.execute(
                text("SELECT id FROM entities WHERE project_id=:project AND id=:id"),
                {"project": project_id, "id": sources[0].owner_id},
            )
            .scalars()
            .all()
        )
        return [
            {
                "settings": tuple(settings),
                "branch": current_project_branch_id(),
                "public": is_public_disclosure(),
                "visible": visible,
            }
        ]

    monkeypatch.setattr(cohort_execution, "query_cohort_rows", read)
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        selected_branch_scope(branch_id),
        public_disclosure(),
        statement_budget(statement_ms=3000, total_seconds=30),
    ):
        with Session(engine) as session:
            rows = cohort_execution.execute_cohort_jobs(
                session,
                jobs=[(None, [source]) for source in sources],
                project_id=fixture.project,
                tenant_id=fixture.tenant,
                property_names=["score"],
                request=object(),
                max_workers=2,
            )

    assert [row["settings"][:2] for row in rows] == [
        (str(fixture.tenant), fixture.principal.principal_id),
    ] * 2
    assert all(0 < row["settings"][2] <= 3000 for row in rows)
    assert [row["branch"] for row in rows] == [branch_id, branch_id]
    assert [row["public"] for row in rows] == [True, True]
    assert [row["visible"] for row in rows] == [[open_id], []]
