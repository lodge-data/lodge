"""A rule fires only when its condition holds for the object.

The condition was stored and shown to authors but never evaluated, so every
rule on a trigger fired together: a receipt read in full entered
``extracted`` and was sent back to its submitter as unreadable before the
rule that codes it could run.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlmodel import Session, select

from backend.models.knowledge.operational_rules import OperationalRuleFiring
from backend.models.projects.projects import Project
from backend.modules.ontology.rules.authorship import (
    OperationalRuleValidationError,
    write_operational_rule,
)
from backend.modules.ontology.rules.conditions import condition_holds
from backend.modules.ontology.rules.evaluate import evaluate_rule
from backend.modules.ontology.rules.occurrence import state_entered_key
from backend.tests.unit.operations.test_operational_rules_core import _rule, _seed

pytestmark = pytest.mark.unit


def test_only_the_rule_whose_condition_holds_fires(
    db_session: Session, project: Project, admin_user
) -> None:
    entity = _seed(db_session, project)
    entity.properties = {**(entity.properties or {}), "extraction_outcome": "complete"}
    db_session.add(entity)
    code_it = _rule(db_session, project, admin_user, name="code it", op_name="code_it")
    code_it.condition = {"property": "extraction_outcome", "op": "neq", "value": "unreadable"}
    ask = _rule(db_session, project, admin_user, name="ask", op_name="ask_submitter")
    ask.condition = {"property": "extraction_outcome", "op": "eq", "value": "unreadable"}
    db_session.flush()
    key = state_entered_key(
        entity_id=entity.id, to_state="drafting", entered_at=datetime.now(timezone.utc)
    )

    fired = evaluate_rule(
        db_session, rule=code_it, entity=entity, occurrence_key=key, actor_id=admin_user.id
    )
    skipped = evaluate_rule(
        db_session, rule=ask, entity=entity, occurrence_key=key, actor_id=admin_user.id
    )
    db_session.flush()

    assert fired.fired is True
    assert (skipped.fired, skipped.reason) == (False, "condition does not hold")
    firings = db_session.exec(select(OperationalRuleFiring.rule_id)).all()
    assert firings == [code_it.id]


@pytest.mark.parametrize(
    ("condition", "properties", "holds"),
    [
        ({}, {}, True),
        ({"property": "o", "op": "eq", "value": "Unreadable"}, {"o": "unreadable"}, True),
        ({"property": "o", "op": "neq", "value": "unreadable"}, {"o": "complete"}, True),
        ({"property": "o", "op": "neq", "value": "unreadable"}, {}, True),
        ({"property": "c", "op": "lt", "value": 0.75}, {"c": "0.5"}, True),
        ({"property": "c", "op": "lt", "value": 0.75}, {}, False),
        ({"property": "c", "op": "between", "value": [1, 2]}, {"c": 3}, False),
        ({"property": "d", "op": "in", "value": ["a", "b"]}, {"d": "b"}, True),
        ({"property": "q", "op": "exists"}, {"q": ""}, False),
        ({"property": "o", "op": "ne", "value": "x"}, {"o": "y"}, False),
    ],
)
def test_condition_operators(condition, properties, holds) -> None:
    assert condition_holds(condition, properties) is holds


def test_authoring_refuses_an_operator_the_evaluator_does_not_know(
    db_session: Session, project: Project, admin_user
) -> None:
    _seed(db_session, project)
    rule = _rule(db_session, project, admin_user)
    with pytest.raises(OperationalRuleValidationError, match="condition.op"):
        write_operational_rule(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=admin_user.id,
            values={
                "name": "code it",
                "operation_type_id": str(rule.operation_type_id),
                "trigger_kind": "state_entered",
                "trigger_config": {"state": "drafting"},
                "condition": {"property": "o", "op": "ne", "value": "x"},
            },
        )


@pytest.mark.parametrize(
    ("value", "actual", "expected"),
    [
        ("2026-11-01", "2026-10-30", True),
        ("2026-11-01", "2026-12-31", False),
        ({"relative": "today"}, "2026-10-31", True),
        ({"relative": "today"}, "2026-11-01", False),
        ({"relative": "now"}, "2026-11-01T00:00:00-05:00", True),
        ({"relative": "now"}, "2026-11-01T06:00:00Z", False),
        ({"relative": "today"}, "2026-10-31T10:00:00Z", False),
        ("2026-11-01T00:00:00Z", "2026-10-31T23:59:00", False),
    ],
)
def test_dates_and_instants(value, actual, expected) -> None:
    assert (
        condition_holds(
            {"property": "due", "op": "lt", "value": value},
            {"due": actual},
            timezone_name="America/Chicago",
            now=datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc),
        )
        is expected
    )


def test_current_date_uses_rule_timezone() -> None:
    rule = {"property": "due", "op": "lt", "value": {"relative": "today"}}
    instant = datetime(2026, 11, 1, 4, tzinfo=timezone.utc)
    assert condition_holds(rule, {"due": "2026-10-31"}, now=instant, timezone_name="UTC")
    assert not condition_holds(
        rule, {"due": "2026-10-31"}, now=instant, timezone_name="America/Chicago"
    )


@pytest.mark.parametrize("value", ["today", "2026-02-30", {"relativ": "today"}, float("nan")])
def test_authoring_rejects_unsupported_ordered_values(value) -> None:
    from backend.modules.ontology.rules.conditions import validate_condition

    with pytest.raises(ValueError, match="ordered condition"):
        validate_condition({"property": "due", "op": "lt", "value": value})


@pytest.mark.parametrize(
    "condition",
    [
        {"property": "due", "op": {"typo": "lt"}, "value": 1},
        {"property": {"name": "due"}, "op": "lt", "value": 1},
        {"property": "due", "op": "eq"},
        {"property": "due", "op": "exists", "value": "ignored"},
        {"property": "due", "op": "between", "value": [1, "2026-01-01"]},
    ],
)
def test_authoring_rejects_invalid_condition_shapes(condition) -> None:
    from backend.modules.ontology.rules.conditions import validate_condition

    with pytest.raises(ValueError):
        validate_condition(condition)
