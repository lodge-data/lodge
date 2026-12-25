"""Effective severity: what the author declared, escalated by what happened.

Three properties are pinned here and each one fails silently if it breaks:

1. A FAILED FIRING IS ALWAYS CRITICAL. This is the whole reason the module
   exists. The automation could not act, and nothing else is watching the
   object -- so a failure shown at the author's declared level is an alerting
   surface that stops alerting exactly when it is needed.
2. ESCALATION NEVER GOES DOWN. A ``succeeded`` firing of a critical rule is
   still critical; succeeding at telling you the tank is empty does not make
   the tank less empty.
3. THE SQL AND THE PYTHON AGREE ON EVERY CELL. The route orders a capped list
   by a SQL rank and returns a Python-computed severity. Two readings of one
   rule is how a cap comes to drop the rows a response then labels critical,
   so the whole cross product is walked against a real database rather than
   spot-checked.

The COPY test at the bottom is here rather than in a migration test because
the failure it guards is a runtime one: a bulk writer that omits ``severity``
must land on the column default, not on a NotNullViolation.
"""

from __future__ import annotations

import itertools
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.io.postgres_copy import copy_insert_values
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.operational_rules import (
    DEFAULT_RULE_SEVERITY,
    RULE_FIRING_STATUSES,
    RULE_SEVERITIES,
    OperationalRule,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.rules.severity import (
    at_least,
    effective_severity,
    normalize_severity,
    severity_rank,
    severity_rank_sql,
)
from backend.tests.support.alert_seed_helpers import operation_type, operational_facility_type

pytestmark = pytest.mark.unit

# Every status ``ck_ontology_operation_run_status`` admits, plus the absence of
# a run. Taken from the model's own CHECK rather than retyped, so a new status
# added to the operation runtime shows up here as a failing cell instead of as
# an untested branch.
_RUN_STATUSES: tuple[str | None, ...] = (
    None,
    "draft",
    "pending_approval",
    "approved",
    "executing",
    "pending_output_review",
    "succeeded",
    "failed",
    "cancelled",
)


class TestTheAutomationCouldNotAct:
    @pytest.mark.parametrize("declared", RULE_SEVERITIES)
    @pytest.mark.parametrize("run_status", _RUN_STATUSES)
    def test_a_failed_firing_is_critical_whatever_its_author_said(
        self, declared: str, run_status: str | None
    ) -> None:
        assert (
            effective_severity(declared=declared, firing_status="failed", run_status=run_status)
            == "critical"
        )

    @pytest.mark.parametrize("declared", RULE_SEVERITIES)
    def test_a_failed_run_is_critical(self, declared: str) -> None:
        assert (
            effective_severity(declared=declared, firing_status="succeeded", run_status="failed")
            == "critical"
        )

    @pytest.mark.parametrize("declared", RULE_SEVERITIES)
    def test_a_cancelled_run_does_not_escalate(self, declared: str) -> None:
        """Somebody chose that. A decision is not a failure."""

        assert (
            effective_severity(declared=declared, firing_status="succeeded", run_status="cancelled")
            == declared
        )


class TestBlockedOnAPerson:
    def test_pending_approval_lifts_info_to_warning(self) -> None:
        assert (
            effective_severity(
                declared="info", firing_status="succeeded", run_status="pending_approval"
            )
            == "warning"
        )

    def test_agent_output_waiting_for_review_lifts_info_to_warning(self) -> None:
        assert (
            effective_severity(
                declared="info", firing_status="succeeded", run_status="pending_output_review"
            )
            == "warning"
        )

    def test_pending_approval_does_not_lower_critical(self) -> None:
        assert (
            effective_severity(
                declared="critical",
                firing_status="succeeded",
                run_status="pending_approval",
            )
            == "critical"
        )


class TestEscalationIsOneWay:
    @pytest.mark.parametrize("declared", RULE_SEVERITIES)
    @pytest.mark.parametrize("firing_status", RULE_FIRING_STATUSES)
    @pytest.mark.parametrize("run_status", _RUN_STATUSES)
    def test_the_result_is_never_below_the_declaration(
        self, declared: str, firing_status: str, run_status: str | None
    ) -> None:
        result = effective_severity(
            declared=declared, firing_status=firing_status, run_status=run_status
        )
        assert severity_rank(result) >= severity_rank(declared)

    def test_a_succeeded_critical_firing_stays_critical(self) -> None:
        assert (
            effective_severity(
                declared="critical", firing_status="succeeded", run_status="succeeded"
            )
            == "critical"
        )


class TestUnrecognisedValues:
    def test_an_unknown_declaration_reads_as_the_default(self) -> None:
        # Only reachable from a row written before the CHECK or from a hand
        # edit. Guessing "info" would be guessing in the quiet direction.
        assert normalize_severity("catastrophic") == DEFAULT_RULE_SEVERITY
        assert normalize_severity(None) == DEFAULT_RULE_SEVERITY

    def test_at_least_raises_but_never_lowers(self) -> None:
        assert at_least("info", "warning") == "warning"
        assert at_least("critical", "warning") == "critical"


class TestTheSqlAgreesWithThePython:
    def test_every_cell_of_the_cross_product_matches(self, db_session: Session) -> None:
        """The one test that keeps the cap honest.

        The route ORDERS by the SQL rank and RETURNS the Python severity. If
        they disagree on any cell, a busy project's cap drops rows the response
        would have labelled critical, and no status code anywhere reports it.
        """

        expression = severity_rank_sql(
            declared="probe.declared",
            firing_status="probe.firing_status",
            run_status="probe.run_status",
        )
        cells = list(itertools.product(RULE_SEVERITIES, RULE_FIRING_STATUSES, _RUN_STATUSES))
        # 3 severities x 3 firing statuses x 9 run statuses. Asserted, because a
        # silently shrinking parameter set is how a cross-product test becomes a
        # spot check without anybody noticing.
        assert len(cells) == 81

        rows = db_session.execute(
            text(
                f"""
                SELECT probe.declared AS declared,
                       probe.firing_status AS firing_status,
                       probe.run_status AS run_status,
                       {expression} AS rank
                  FROM (
                    SELECT unnest(:declared) AS declared,
                           unnest(:firing_statuses) AS firing_status,
                           unnest(:run_statuses) AS run_status
                  ) probe
                """
            ),
            {
                "declared": [cell[0] for cell in cells],
                "firing_statuses": [cell[1] for cell in cells],
                "run_statuses": [cell[2] for cell in cells],
            },
        ).mappings()

        checked = 0
        for row in rows:
            expected = effective_severity(
                declared=row["declared"],
                firing_status=row["firing_status"],
                run_status=row["run_status"],
            )
            assert row["rank"] == severity_rank(expected), (
                f"declared={row['declared']} firing={row['firing_status']} "
                f"run={row['run_status']}: SQL ranked {row['rank']}, "
                f"Python said {expected}"
            )
            checked += 1
        assert checked == len(cells)


class TestBulkWritersLandOnTheDefault:
    def test_copy_insert_values_may_omit_severity(
        self, db_session: Session, project: Project
    ) -> None:
        """The failure this repo has now hit three times.

        ``copy_insert_values`` writes only the columns it was handed. A NOT
        NULL column whose default lives in the Python model alone fails that
        COPY with a NotNullViolation the first time a bulk writer omits it, and
        it fails in a worker rather than in a request.
        """

        operational_facility_type(db_session, project)
        action = operation_type(db_session, project)
        rule_id = uuid.uuid4()

        written = copy_insert_values(
            db_session,
            table=OperationalRule.__table__,
            values=[
                {
                    "id": rule_id,
                    # Stamped by the caller, as every real bulk writer does:
                    # the timestamp mixin's defaults are Python-side and this
                    # test is about ``severity``, not about them.
                    "created_at": datetime.now(timezone.utc),
                    "updated_at": datetime.now(timezone.utc),
                    "tenant_id": project.tenant_id,
                    "project_id": project.id,
                    "name": "bulk written rule",
                    "entity_type": "facility",
                    "trigger_kind": "state_entered",
                    "trigger_config": {"state": "idle"},
                    "condition": {},
                    "effect_kind": "propose_operation",
                    "operation_type_id": action.id,
                    "parameter_bindings": {},
                    "enabled": False,
                    "timezone_name": "UTC",
                    # severity deliberately absent.
                }
            ],
        )
        assert written == 1

        stored = db_session.exec(select(OperationalRule).where(OperationalRule.id == rule_id)).one()
        assert stored.severity == DEFAULT_RULE_SEVERITY

    def test_the_database_refuses_a_severity_outside_the_three(
        self, db_session: Session, project: Project
    ) -> None:
        operational_facility_type(db_session, project)
        action = operation_type(db_session, project, name="escalate")
        db_session.add(
            OperationalRule(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="bad severity",
                entity_type="facility",
                trigger_kind="state_entered",
                trigger_config={"state": "running"},
                operation_type_id=action.id,
                severity="catastrophic",
            )
        )
        with pytest.raises(Exception) as caught:
            db_session.flush()
        assert "ck_operational_rule_severity" in str(caught.value)
        db_session.rollback()


def test_the_run_statuses_probed_here_are_the_ones_the_runtime_can_write() -> None:
    """A status the operation runtime can produce and this module never sees
    is an untested escalation branch, so the two lists are compared rather
    than trusted."""

    check = next(
        constraint
        for constraint in OntologyOperationRun.__table__.constraints
        if getattr(constraint, "name", "") == "ck_ontology_operation_run_status"
    )
    declared = {
        token.strip().strip("'")
        for token in str(check.sqltext).split("(", 1)[1].rsplit(")", 1)[0].split(",")
    }
    assert declared == {status for status in _RUN_STATUSES if status is not None}
