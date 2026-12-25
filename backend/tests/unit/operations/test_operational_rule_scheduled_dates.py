"""Scheduled rules compare due dates against the current date."""

from datetime import datetime, timedelta, timezone

from sqlmodel import Session

from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.rules.authorship import set_rule_enabled
from backend.modules.ontology.rules.dispatch import sweep_scheduled_rules_for_project
from backend.tests.unit.operations.test_operational_rule_dispatch import _proposals, _rule, _seed


def test_scheduled_date_condition_fires_for_overdue_not_future(
    db_session: Session, project: Project, admin_user
) -> None:
    overdue = _seed(db_session, project, name="Overdue")
    future = _seed(db_session, project, name="Future")
    today = datetime.now(timezone.utc).date()
    overdue.properties = {"response_due": (today - timedelta(days=1)).isoformat()}
    future.properties = {"response_due": (today + timedelta(days=1)).isoformat()}
    rule = _rule(
        db_session,
        project,
        admin_user,
        trigger_kind="schedule",
        trigger_config={"schedule": "*/5 * * * *"},
        op_name="check_due",
    )
    rule.condition = {"property": "response_due", "op": "lt", "value": {"relative": "today"}}
    rule.effect_kind = "execute_operation"
    operation = db_session.get(OntologyOperationTypeDefinition, rule.operation_type_id)
    operation.approval_policy = {"requires_approval": False, "allow_auto_execute": True}
    operation.effect_schema = {
        "effects": [{"kind": "update_target_properties", "properties": {"overdue": True}}]
    }
    db_session.add(operation)
    now = datetime.now(timezone.utc)
    rule.next_fire_at = now - timedelta(minutes=1)
    db_session.add(overdue)
    db_session.add(future)
    db_session.add(rule)
    db_session.flush()

    result = sweep_scheduled_rules_for_project(db_session, project_id=project.id, now=now)
    db_session.flush()
    assert result["fired"] == 1
    assert [row.entity_id for row in _proposals(db_session)] == [overdue.id]
    db_session.refresh(overdue)
    db_session.refresh(future)
    assert overdue.properties["overdue"] is True
    assert "overdue" not in future.properties


def test_rearmed_schedule_waits_for_next_bucket_before_running(
    db_session: Session, project: Project, admin_user
) -> None:
    overdue = _seed(db_session, project, name="Overdue")
    overdue.properties = {
        "response_due": (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    }
    rule = _rule(
        db_session,
        project,
        admin_user,
        trigger_kind="schedule",
        trigger_config={"schedule": "*/30 * * * *"},
        op_name="rearmed_due",
    )
    rule.condition = {"property": "response_due", "op": "lt", "value": {"relative": "today"}}
    rule.effect_kind = "execute_operation"
    operation = db_session.get(OntologyOperationTypeDefinition, rule.operation_type_id)
    operation.approval_policy = {"requires_approval": False, "allow_auto_execute": True}
    operation.effect_schema = {
        "effects": [{"kind": "update_target_properties", "properties": {"overdue": True}}]
    }
    rule.enabled = False
    rule.next_fire_at = datetime.now(timezone.utc) - timedelta(days=1)
    set_rule_enabled(rule, True)
    next_fire = rule.next_fire_at
    db_session.add_all([overdue, operation, rule])
    db_session.flush()

    early = sweep_scheduled_rules_for_project(
        db_session, project_id=project.id, now=datetime.now(timezone.utc)
    )
    assert early["fired"] == 0
    db_session.refresh(overdue)
    assert "overdue" not in overdue.properties

    on_time = sweep_scheduled_rules_for_project(db_session, project_id=project.id, now=next_fire)
    assert on_time["fired"] == 1
    db_session.refresh(overdue)
    assert overdue.properties["overdue"] is True
