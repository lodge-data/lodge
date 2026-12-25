"""An operation gate builds its candidate list only when something can be denied.

``operation_admitted_sql`` asks ``lodge_access_operations_may_deny`` first. With
no hold or operation rule for the kind, the denial probe (and the read of every
project record it needs) never runs. With one, the gate refuses exactly as
before, and a grant lifts the refusal.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.property_filters import PROJECT_ENTITY_IDS_SQL
from backend.modules.permissions.data_access.operation_gate import operation_admitted_sql
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.integration.tabular.test_read_cache_page import _seed
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_operation,
)

pytestmark = pytest.mark.integration


def _gated(session: Session, project: Project) -> tuple[set, str]:
    """The project's entities a public read admits, and the statement's plan."""

    predicate, params = operation_admitted_sql(
        kind=AssetKind.ENTITY,
        id_sql="entity_row.id",
        candidate_ids_sql=PROJECT_ENTITY_IDS_SQL,
        operation="read",
        prefix="probe",
    )
    sql = (
        "SELECT entity_row.id FROM entities entity_row "
        f"WHERE entity_row.project_id = :project_id AND {predicate}"
    )
    bound = {**params, "project_id": project.id}
    ids = set(session.scalars(text(sql), bound))
    plan = "\n".join(
        row[0] for row in session.execute(text(f"EXPLAIN (ANALYZE, COSTS OFF) {sql}"), bound)
    )
    return ids, plan


def _probe_line(plan: str) -> str:
    return next(line for line in plan.splitlines() if "lodge_denied_access_operations" in line)


def _may_deny(session: Session, project: Project, kind: str, operations: list[str]) -> bool:
    return bool(
        session.scalar(
            text("SELECT lodge_access_operations_may_deny(:project, :kind, CAST(:ops AS text[]))"),
            {"project": project.id, "kind": kind, "ops": operations},
        )
    )


def test_a_public_read_skips_the_denial_probe_when_nothing_can_be_denied(
    db_session, project, member
):
    people = _seed(db_session, project)

    with _as(project, member), public_disclosure():
        ids, plan = _gated(db_session, project)

    assert ids == {person.id for person in people.values()}
    assert "never executed" in _probe_line(plan), plan


def test_an_operation_rule_still_refuses_and_a_grant_admits(db_session, project, member):
    people = _seed(db_session, project)
    everyone = {person.id for person in people.values()}
    ada = people["Ada"].id
    keys = define_dimension(db_session, project, "embed-fast-path", ["staff"])
    restrict_operation(db_session, keys, "entity", ada, "embed", "staff")
    db_session.commit()

    with _as(project, member) as principal, public_disclosure():
        refused, plan = _gated(db_session, project)
        assert "never executed" not in _probe_line(plan), plan
        grant_principal(db_session, keys, principal, "staff")
        admitted, _ = _gated(db_session, project)

    assert refused == everyone - {ada}
    assert admitted == everyone


def test_may_deny_is_true_wherever_the_denial_function_could_deny(db_session, project, member):
    people = _seed(db_session, project)
    keys = define_dimension(db_session, project, "embed-may-deny", ["staff"])

    with _as(project, member):
        assert not _may_deny(db_session, project, "entity", ["embed"])
        assert not _may_deny(db_session, project, "relationship", ["embed"])
        # Refused inputs defer to the denial function, which raises on them.
        assert _may_deny(db_session, project, "entity", ["embed", "unknown"])
        assert _may_deny(db_session, project, "not_a_kind", ["embed"])
        assert _may_deny(db_session, project, "entity", [])

    restrict_operation(db_session, keys, "entity", people["Ada"].id, "embed", "staff")
    db_session.commit()

    with _as(project, member):
        assert _may_deny(db_session, project, "entity", ["embed"])
        assert _may_deny(db_session, project, "entity", ["export", "embed"])
        assert not _may_deny(db_session, project, "entity", ["export"])
        assert not _may_deny(db_session, project, "relationship", ["embed"])

    # Without an access principal the denial function denies everything.
    with tenant_scope(project.tenant_id):
        db_session.rollback()
        assert _may_deny(db_session, project, "entity", ["embed"])
