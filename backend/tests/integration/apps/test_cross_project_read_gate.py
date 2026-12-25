"""Relationship reads of a project that links nowhere skip the cross-project arms.

The foreign project list behind every relationship read is gated by one probe.
A project without a foreign edge or a type declaring a foreign side never runs
the arms that collect other projects, and its endpoints are compared with the
project id first, as before step 10.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.registry.relationships import create_relationship
from backend.modules.ontology.read_models.foreign_endpoints_sql import FOREIGN_PROJECTS_CTE
from backend.tests.support.branch_main_writes import projection_envelope
from backend.tests.support.cross_project_world import TYPE_NAME, build_world

pytestmark = pytest.mark.integration

_PROBE = f"WITH {FOREIGN_PROJECTS_CTE} SELECT ARRAY(SELECT project_id FROM foreign_projects)"


def _gated_union(plan: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The foreign_projects CTE node and its data children (not the gate's InitPlans)."""

    if plan.get("Subplan Name") == "CTE foreign_projects":
        rows = [
            child
            for child in plan.get("Plans", [])
            if child.get("Parent Relationship") not in ("InitPlan", "SubPlan")
        ]
        return plan, rows
    for child in plan.get("Plans", []):
        try:
            return _gated_union(child)
        except LookupError:
            continue
    raise LookupError("foreign_projects CTE not in plan")


def _explain(session: Session, project_id) -> dict[str, Any]:
    raw = session.execute(
        text(f"EXPLAIN (ANALYZE, FORMAT JSON) {_PROBE}"), {"project_id": project_id}
    ).scalar_one()
    return (json.loads(raw) if isinstance(raw, str) else raw)[0]["Plan"]


def test_a_project_without_foreign_links_never_runs_the_linked_arms(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)

    assert db_session.execute(text(_PROBE), {"project_id": world.owner.id}).scalar_one() == []
    cte, rows = _gated_union(_explain(db_session, world.owner.id))

    assert "One-Time Filter" in cte
    assert rows and [child["Actual Loops"] for child in rows] == [0] * len(rows)


def test_a_linking_project_lists_its_owner(db_session: Session, project, admin_user) -> None:
    world = build_world(db_session, project, admin_user.id)
    create_relationship(
        db_session,
        world.home.id,
        world.person.id,
        world.team.id,
        TYPE_NAME,
        projection_envelope=projection_envelope(db_session, world.home),
    )
    db_session.commit()

    listed = db_session.execute(text(_PROBE), {"project_id": world.home.id}).scalar_one()

    assert listed == [world.owner.id]
    _cte, rows = _gated_union(_explain(db_session, world.home.id))
    assert [child["Actual Loops"] for child in rows] == [1] * len(rows)
