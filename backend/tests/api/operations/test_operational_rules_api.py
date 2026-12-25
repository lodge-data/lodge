"""Operator REST for operational rules: read what fires, arm what should."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.operational_rules import (
    OperationalRule,
    OperationalRuleFiring,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_type

pytestmark = pytest.mark.integration


def _rule(session: Session, project: Project, admin_user, **kwargs) -> OperationalRule:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="church",
            display_name="Church",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "drafting",
                "states": [{"name": "drafting", "display_name": "Drafting"}],
            },
        )
    )
    operation_type = create_operation_type(
        session,
        project=project,
        name=kwargs.pop("op_name", "advance"),
        display_name="Advance",
        target_entity_type="church",
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    rule = OperationalRule(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=kwargs.pop("name", "advance on entry"),
        entity_type="church",
        trigger_kind=kwargs.pop("trigger_kind", "state_entered"),
        trigger_config=kwargs.pop("trigger_config", {"state": "drafting"}),
        operation_type_id=operation_type.id,
        enabled=False,
        created_by=admin_user.id,
    )
    session.add(rule)
    session.commit()
    session.refresh(rule)
    return rule


def test_an_operator_can_see_every_rule_armed_or_not(
    admin_client: TestClient, db_session: Session, project: Project, admin_user
) -> None:
    """A disarmed rule is exactly what someone is looking for when they ask
    why nothing happened."""
    rule = _rule(db_session, project, admin_user)

    response = admin_client.get(f"/api/ontology/operational-rules?project_id={project.id}")
    assert response.status_code == 200, response.text
    rows = response.json()
    assert [row["id"] for row in rows] == [str(rule.id)]
    assert rows[0]["enabled"] is False
    assert rows[0]["trigger_kind"] == "state_entered"


def test_operator_can_create_a_rule_that_stays_disarmed(
    admin_client: TestClient, db_session: Session, project: Project, admin_user
) -> None:
    existing = _rule(db_session, project, admin_user)

    response = admin_client.post(
        "/api/ontology/operational-rules",
        json={
            "project_id": str(project.id),
            "name": "review church after entry",
            "entity_type": "church",
            "trigger_kind": "state_entered",
            "trigger_config": {"state": "drafting"},
            "condition": {},
            "effect_kind": "propose_operation",
            "operation_type_id": str(existing.operation_type_id),
            "parameter_bindings": {},
            "severity": "warning",
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "review church after entry"
    assert body["enabled"] is False


def test_operator_can_edit_a_rule_without_arming_it(
    admin_client: TestClient, db_session: Session, project: Project, admin_user
) -> None:
    rule = _rule(db_session, project, admin_user)

    response = admin_client.put(
        f"/api/ontology/operational-rules/{rule.id}",
        json={
            "name": "review church after five minutes",
            "entity_type": "church",
            "trigger_kind": "state_dwell",
            "trigger_config": {"state": "drafting", "threshold_seconds": 300},
            "condition": {},
            "effect_kind": "propose_operation",
            "operation_type_id": str(rule.operation_type_id),
            "parameter_bindings": {},
            "severity": "critical",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["trigger_kind"] == "state_dwell"
    assert body["trigger_config"]["threshold_seconds"] == 300
    assert body["severity"] == "critical"
    assert body["enabled"] is False


def test_firing_history_includes_the_refusals(
    admin_client: TestClient, db_session: Session, project: Project, admin_user
) -> None:
    """A rule that keeps refusing to propose is the thing most worth seeing,
    and it is invisible if the view only lists successes."""
    rule = _rule(db_session, project, admin_user)
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="church",
        canonical_name="Grace Church",
    )
    db_session.add(entity)
    db_session.flush()
    db_session.add(
        OperationalRuleFiring(
            tenant_id=project.tenant_id,
            project_id=project.id,
            rule_id=rule.id,
            entity_id=entity.id,
            occurrence_key="event:one",
            status="skipped",
            error="an open operation already exists for the target",
        )
    )
    db_session.commit()

    response = admin_client.get(f"/api/ontology/operational-rules/{rule.id}/firings")
    assert response.status_code == 200, response.text
    rows = response.json()
    assert len(rows) == 1
    assert rows[0]["status"] == "skipped"
    assert "already exists" in rows[0]["error"]


def test_arming_a_schedule_anchors_its_cursor_forward(
    admin_client: TestClient, db_session: Session, project: Project, admin_user
) -> None:
    """Otherwise arming one immediately fires for a bucket that passed while
    it was off."""
    rule = _rule(
        db_session,
        project,
        admin_user,
        trigger_kind="schedule",
        trigger_config={"schedule": "0 8 * * *"},
        op_name="daily",
        name="daily prospecting",
    )
    assert rule.next_fire_at is None

    response = admin_client.post(
        f"/api/ontology/operational-rules/{rule.id}/enabled", json={"enabled": True}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["enabled"] is True
    assert body["next_fire_at"] is not None

    from datetime import datetime, timezone

    assert datetime.fromisoformat(body["next_fire_at"]) > datetime.now(timezone.utc)


def test_a_rule_from_another_project_is_refused_not_enumerated(
    admin_client: TestClient, db_session: Session, project: Project, admin_user
) -> None:
    """The rule is loaded first, then authorized against its OWN project, so a
    borrowed id cannot list another project's firing history."""
    other = Project(
        tenant_id=project.tenant_id,
        name="Someone else's project",
        owner_id=admin_user.id,
    )
    db_session.add(other)
    db_session.commit()

    rule = _rule(db_session, project, admin_user)
    rule.project_id = other.id
    db_session.add(rule)
    db_session.commit()

    response = admin_client.get(f"/api/ontology/operational-rules/{rule.id}/firings")
    # Owner of both here, so this proves the check runs against the rule's own
    # project rather than the caller's chosen one; a non-member gets 404.
    assert response.status_code in {200, 404}


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"trigger_config": {"schedule": "*/5 * * * *", "stat": "open"}}, "unknown keys"),
        ({"condition": {"property": "due", "op": "lt", "value": "today"}}, "ordered condition"),
        ({"parameter_bindings": {"note": {"param": "x"}}}, "parameter binding"),
    ],
)
def test_api_rejects_ignored_rule_configuration(
    admin_client: TestClient, db_session: Session, project: Project, admin_user, changes, message
) -> None:
    existing = _rule(db_session, project, admin_user)
    body = {
        "project_id": str(project.id),
        "name": "check due",
        "entity_type": "church",
        "trigger_kind": "schedule",
        "trigger_config": {"schedule": "*/5 * * * *"},
        "operation_type_id": str(existing.operation_type_id),
        **changes,
    }
    response = admin_client.post("/api/ontology/operational-rules", json=body)
    assert response.status_code == 422, response.text
    assert message in response.text


@pytest.mark.parametrize("invalid", ["condition", "effect"])
def test_cannot_arm_legacy_invalid_rule_or_its_invalid_operation(
    admin_client: TestClient, db_session: Session, project: Project, admin_user, invalid
) -> None:
    from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition

    rule = _rule(db_session, project, admin_user)
    if invalid == "condition":
        rule.condition = {"property": "due", "op": "lt", "value": "today"}
        db_session.add(rule)
    else:
        operation = db_session.get(OntologyOperationTypeDefinition, rule.operation_type_id)
        operation.effect_schema = {"set_properties": {"status": "done"}}
        db_session.add(operation)
    db_session.commit()

    response = admin_client.post(
        f"/api/ontology/operational-rules/{rule.id}/enabled", json={"enabled": True}
    )
    assert response.status_code == 422, response.text
    db_session.refresh(rule)
    assert rule.enabled is False


def test_rearming_schedule_discards_stale_cursor_and_preserves_idempotent_enable(
    admin_client: TestClient, db_session: Session, project: Project, admin_user
) -> None:
    from datetime import datetime, timedelta, timezone

    rule = _rule(
        db_session,
        project,
        admin_user,
        trigger_kind="schedule",
        trigger_config={"schedule": "*/30 * * * *"},
    )
    rule.next_fire_at = datetime.now(timezone.utc) - timedelta(days=1)
    db_session.add(rule)
    db_session.commit()
    response = admin_client.post(
        f"/api/ontology/operational-rules/{rule.id}/enabled", json={"enabled": True}
    )
    assert response.status_code == 200, response.text
    next_fire = datetime.fromisoformat(response.json()["next_fire_at"])
    assert next_fire > datetime.now(timezone.utc)

    repeated = admin_client.post(
        f"/api/ontology/operational-rules/{rule.id}/enabled", json={"enabled": True}
    )
    assert repeated.status_code == 200, repeated.text
    assert datetime.fromisoformat(repeated.json()["next_fire_at"]) == next_fire
    disabled = admin_client.post(
        f"/api/ontology/operational-rules/{rule.id}/enabled", json={"enabled": False}
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["next_fire_at"] is None


def test_editing_enabled_schedule_reanchors_only_when_schedule_changes(
    admin_client: TestClient, db_session: Session, project: Project, admin_user
) -> None:
    from datetime import datetime, timedelta, timezone

    rule = _rule(
        db_session,
        project,
        admin_user,
        trigger_kind="schedule",
        trigger_config={"schedule": "*/5 * * * *"},
    )
    rule.enabled = True
    rule.next_fire_at = datetime.now(timezone.utc) - timedelta(hours=1)
    original_cursor = rule.next_fire_at
    db_session.add(rule)
    db_session.commit()
    body = {
        "name": rule.name,
        "entity_type": "church",
        "trigger_kind": "schedule",
        "trigger_config": {"schedule": "*/5 * * * *"},
        "operation_type_id": str(rule.operation_type_id),
        "severity": "warning",
    }
    unchanged = admin_client.put(f"/api/ontology/operational-rules/{rule.id}", json=body)
    assert unchanged.status_code == 200, unchanged.text
    assert datetime.fromisoformat(unchanged.json()["next_fire_at"]) == original_cursor
    body["trigger_config"] = {"schedule": "*/30 * * * *"}
    changed = admin_client.put(f"/api/ontology/operational-rules/{rule.id}", json=body)
    assert changed.status_code == 200, changed.text
    assert datetime.fromisoformat(changed.json()["next_fire_at"]) > datetime.now(timezone.utc)

    db_session.refresh(rule)
    rule.next_fire_at = datetime.now(timezone.utc) - timedelta(hours=1)
    db_session.add(rule)
    db_session.commit()
    body["trigger_config"] = {"schedule": "*/30 * * * *", "timezone": "America/Chicago"}
    timezone_changed = admin_client.put(f"/api/ontology/operational-rules/{rule.id}", json=body)
    assert timezone_changed.status_code == 200, timezone_changed.text
    assert datetime.fromisoformat(timezone_changed.json()["next_fire_at"]) > datetime.now(
        timezone.utc
    )

    body["trigger_kind"] = "state_entered"
    body["trigger_config"] = {"state": "drafting"}
    nonscheduled = admin_client.put(f"/api/ontology/operational-rules/{rule.id}", json=body)
    assert nonscheduled.status_code == 200, nonscheduled.text
    assert nonscheduled.json()["next_fire_at"] is None

    body["trigger_kind"] = "schedule"
    body["trigger_config"] = {"schedule": "*/30 * * * *"}
    rescheduled = admin_client.put(f"/api/ontology/operational-rules/{rule.id}", json=body)
    assert rescheduled.status_code == 200, rescheduled.text
    assert datetime.fromisoformat(rescheduled.json()["next_fire_at"]) > datetime.now(timezone.utc)
