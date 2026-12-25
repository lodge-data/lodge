"""One alert per occurrence, and its run survives opening a branch.

The alerts read joins three tables with three different branch contracts, and
each one fails in a way a naive test passes straight through:

``operational_rule_firings`` is NOT in ``EXACT_BRANCH_SCOPE_TABLES``, so it
gets the overlay -- Main's rows AND the branch's. The dispatcher stamps the
ambient branch on the row and its unique key is
``(rule_id, occurrence_key, project_branch_id)`` with NULLS NOT DISTINCT,
which says outright that a Main row and a branch row for one occurrence
coexist. Without the anti-join the row is not missing and not forbidden -- it
is DOUBLED, two identical halos on one facility, and ``count(*) > 0`` passes
while the map lies. So the assertion here is EXACTLY ONE, and that it is the
branch's row.

``ontology_operation_runs`` IS in that list, so the ORM would scope it exactly
and a Main firing's run would vanish the instant anybody opened a branch. The
alert would survive with ``run_status: null``, which reads as "the rule fired
and did nothing" -- a materially different and untrue claim. So the run half is
asserted inside a branch, not only outside one.

``entity_geo_positions`` goes through the shared overlay, and a branch that
unbinds the type has to take the facility off its own map: the alert must
survive as ``off_map`` rather than keep Main's coordinates.

These run the route's own SQL rather than the HTTP client because a request
carries no checked-out branch -- branch scope is a contextvar the agent's
checkout pins in process, so ``project_branch_scope`` is how a branch reader is
reproduced.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.api.network.geo_alerts import _alerts_sql
from backend.core.ontology.branch_scope import (
    branch_scope_sql_params,
    project_branch_scope,
    selected_branch_scope,
)
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.rules.firing_scope import (
    operation_run_join_sql,
    rule_firing_scope_sql,
)
from backend.tests.support.alert_seed_helpers import (
    alert_rule,
    operation_run,
    operation_type,
    operational_facility_type,
    rule_firing,
)
from backend.tests.support.geo_seed_helpers import place_facility

pytestmark = pytest.mark.unit

_HUNTSVILLE = (-86.58, 34.73)
_OCCURRENCE = "dwell:one"


def _normalized(sql: str) -> str:
    return " ".join(sql.split())


class TestTheScopePredicateShape:
    def test_outside_a_branch_only_main_rows_are_visible(self) -> None:
        sql = _normalized(rule_firing_scope_sql("firing"))
        assert "firing.project_branch_id IS NULL" in sql
        # Nothing to shadow with, so no probe.
        assert "NOT EXISTS" not in sql

    def test_the_tenant_test_stays_btree_searchable(self) -> None:
        sql = _normalized(rule_firing_scope_sql("firing"))
        assert "IS NOT DISTINCT FROM" not in sql
        assert ":tenant_id IS NULL AND firing.tenant_id IS NULL" in sql

    def test_inside_a_branch_the_shadow_is_keyed_on_the_occurrence(self) -> None:
        """NOT on the firing's own id.

        A branch firing is a separate row with its own id claiming the same
        occurrence, which is exactly what the unique index says. Shadowing on
        id would shadow nothing at all and the doubling would survive a test
        that only looked for the words ``NOT EXISTS``.
        """

        with selected_branch_scope(uuid.uuid4()):
            sql = _normalized(rule_firing_scope_sql("firing"))

        assert "FROM operational_rule_firings shadow" in sql
        assert "shadow.rule_id = firing.rule_id" in sql
        assert "shadow.occurrence_key = firing.occurrence_key" in sql
        assert "shadow.id" not in sql

    def test_the_shadow_probe_carries_no_predicate_beyond_identity(self) -> None:
        """Add a filter to the anti-join and a branch row that fails it stops
        shadowing its Main counterpart, so Main's answer reappears as the
        branch's."""

        with selected_branch_scope(uuid.uuid4()):
            sql = _normalized(rule_firing_scope_sql("firing"))

        start = sql.index("NOT EXISTS")
        subquery = sql[start : sql.index(")", sql.index("shadow.project_branch_id"))]
        # Exactly three conditions: the rule, the occurrence, and the branch.
        assert subquery.count(" AND ") == 2
        for leaked in ("shadow.status", "shadow.entity_id", "shadow.error"):
            assert leaked not in subquery

    def test_the_run_join_is_left_and_overlaid_not_exactly_scoped(self) -> None:
        branch = uuid.uuid4()
        with selected_branch_scope(branch):
            sql = _normalized(operation_run_join_sql(run_alias="run", firing_alias="firing"))

        assert sql.startswith("LEFT JOIN ontology_operation_runs run")
        # Both halves of the overlay. Exact scope would be the branch half
        # alone, which is what silently drops a Main firing's run.
        assert "run.project_branch_id IS NULL" in sql
        assert "run.project_branch_id = :current_project_branch_id" in sql


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"branch-{uuid.uuid4().hex[:8]}",
    )
    session.add(branch)
    session.flush()
    return branch


def _rows(session: Session, project: Project) -> list[dict[str, Any]]:
    """The alert population, at whatever branch is pinned."""

    params: dict[str, Any] = {
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "limit": 500,
        "withheld_ids": [],
        **branch_scope_sql_params(),
    }
    return [dict(row) for row in session.execute(text(_alerts_sql()), params).mappings()]


@pytest.fixture
def alerting_project(db_session: Session, project: Project) -> dict[str, Any]:
    """Main holds a placed facility, a rule, a firing, and the run it made."""

    operational_facility_type(db_session, project)
    action = operation_type(db_session, project, allowed_source_states=["stuck"])
    lon, lat = _HUNTSVILLE
    entity = place_facility(db_session, project, "Huntsville Plant", lon=lon, lat=lat)
    rule = alert_rule(db_session, project, operation_type_id=action.id)
    run = operation_run(
        db_session,
        project,
        operation_type_id=action.id,
        target_entity_id=entity.id,
        status="pending_approval",
    )
    firing = rule_firing(
        db_session,
        project,
        rule_id=rule.id,
        entity_id=entity.id,
        occurrence_key=_OCCURRENCE,
        operation_run_id=run.id,
    )
    db_session.commit()
    return {
        "action": action,
        "entity": entity,
        "rule": rule,
        "run": run,
        "firing": firing,
    }


class TestOnMain:
    def test_the_main_firing_arrives_once_with_its_run(
        self, db_session: Session, project: Project, alerting_project: dict[str, Any]
    ) -> None:
        rows = _rows(db_session, project)
        assert len(rows) == 1
        assert rows[0]["id"] == alerting_project["firing"].id
        assert rows[0]["run_status"] == "pending_approval"
        assert rows[0]["lon"] == pytest.approx(_HUNTSVILLE[0])


class TestInsideABranch:
    def test_a_branch_firing_shadows_its_main_row_exactly_once(
        self, db_session: Session, project: Project, alerting_project: dict[str, Any]
    ) -> None:
        """The doubling test, and it has to count.

        A branch that re-fires the same occurrence writes its OWN row while
        Main's sits underneath. Both match the overlay. The bug is one alert
        drawn twice, so ``>= 1`` would pass on the broken code.
        """

        branch = _branch(db_session, project)
        # Written INSIDE the branch, the way the dispatcher writes it: the
        # ambient scope stamps the row, and the write guard refuses a branch id
        # passed from outside.
        with project_branch_scope(branch.id):
            rule_firing(
                db_session,
                project,
                rule_id=alerting_project["rule"].id,
                entity_id=alerting_project["entity"].id,
                occurrence_key=_OCCURRENCE,
                status="failed",
                error="the adapter refused",
            )
            db_session.commit()
            rows = _rows(db_session, project)

        assert len(rows) == 1, rows
        # And it is the BRANCH's row, not Main's.
        assert rows[0]["status"] == "failed"
        assert rows[0]["error"] == "the adapter refused"

    def test_a_main_firing_keeps_its_main_run_inside_a_branch(
        self, db_session: Session, project: Project, alerting_project: dict[str, Any]
    ) -> None:
        """``ontology_operation_runs`` is exactly branch-scoped, so an ORM join
        would return the alert with no run at all -- which reads as "the rule
        fired and did nothing"."""

        branch = _branch(db_session, project)
        db_session.commit()

        with project_branch_scope(branch.id):
            rows = _rows(db_session, project)

        assert len(rows) == 1
        assert rows[0]["run_status"] == "pending_approval"
        assert rows[0]["operation_run_id"] == alerting_project["run"].id

    def test_a_branch_firing_on_an_unshadowed_occurrence_is_additive(
        self, db_session: Session, project: Project, alerting_project: dict[str, Any]
    ) -> None:
        """Shadowing must not swallow a branch's NEW alerts. Both rows stand
        because they claim different occurrences."""

        branch = _branch(db_session, project)
        with project_branch_scope(branch.id):
            rule_firing(
                db_session,
                project,
                rule_id=alerting_project["rule"].id,
                entity_id=alerting_project["entity"].id,
                occurrence_key="dwell:two",
            )
            db_session.commit()
            rows = _rows(db_session, project)

        ids = {row["id"] for row in rows}
        # Two DISTINCT rows: Main's, unshadowed because the branch claims a
        # different occurrence, plus the branch's own.
        assert len(rows) == 2
        assert len(ids) == 2
        assert alerting_project["firing"].id in ids

    def test_main_does_not_see_the_branch_firing(
        self, db_session: Session, project: Project, alerting_project: dict[str, Any]
    ) -> None:
        branch = _branch(db_session, project)
        with project_branch_scope(branch.id):
            rule_firing(
                db_session,
                project,
                rule_id=alerting_project["rule"].id,
                entity_id=alerting_project["entity"].id,
                occurrence_key="dwell:two",
            )
            db_session.commit()

        rows = _rows(db_session, project)
        assert len(rows) == 1
        assert rows[0]["id"] == alerting_project["firing"].id


class TestWhenTheBranchUnbindsTheType:
    def test_the_alert_survives_without_main_s_coordinates(
        self, db_session: Session, project: Project, alerting_project: dict[str, Any]
    ) -> None:
        """A branch can only delete its OWN placement rows, so Main's survive
        the overlay. The binding-visibility join is what takes the facility off
        the branch's map -- and the ALERT must not disappear with it."""

        branch = _branch(db_session, project)
        with project_branch_scope(branch.id):
            operational_facility_type(db_session, project, geo_binding={})
            db_session.commit()
            rows = _rows(db_session, project)

        assert len(rows) == 1
        assert rows[0]["lon"] is None
        assert rows[0]["placement_entity_id"] is None


class TestAFiringWithNoEntity:
    def test_a_project_level_scheduled_firing_is_not_dropped(
        self, db_session: Session, project: Project, alerting_project: dict[str, Any]
    ) -> None:
        """An inner join to ``entities`` would delete it silently."""

        rule_firing(
            db_session,
            project,
            rule_id=alerting_project["rule"].id,
            entity_id=None,
            occurrence_key="sched:2026-08-11T00:00:00+00:00:project",
        )
        db_session.commit()

        rows = _rows(db_session, project)
        assert len(rows) == 2
        entity_less = [row for row in rows if row["entity_id"] is None]
        assert len(entity_less) == 1
        assert entity_less[0]["placement_entity_id"] is None


class TestAnArchivedEntity:
    def test_its_firing_is_not_returned(
        self, db_session: Session, project: Project, alerting_project: dict[str, Any]
    ) -> None:
        """The object is gone. An alert pointing at it can only be noise."""

        from datetime import datetime, timezone

        entity: Entity = alerting_project["entity"]
        entity.archived_at = datetime.now(timezone.utc)
        db_session.add(entity)
        db_session.commit()

        assert _rows(db_session, project) == []
