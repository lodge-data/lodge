"""Execution prerequisites fail closed before dispatch or local effects."""

import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.core.connectors.security.requirements import ConnectionRequired
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.managed_pipelines.connections import check_node_connection
from backend.modules.ontology.operations import create_operation_type
from backend.tests.api.misc.test_contextual_connections import (
    account_connection,
    proposal,
    share_without_unattended_use,
)
from backend.tests.api.ontology.test_ontology_operations import _seed_entity

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("stage", ["approve", "execute"])
def test_revocation_blocks_before_any_action_effect(
    admin_client, db_session, project, admin_user, stage
):
    from backend.models.knowledge.entities import Entity

    connector, account = account_connection(
        db_session, project, admin_user, actions=["quickbooks.Purchase.create"]
    )
    body = proposal(db_session, project, admin_user)
    body["connector_id"] = str(connector.id)
    response = admin_client.post("/api/ontology/operation-runs", json=body)
    assert response.status_code == 201, response.text
    run_id = response.json()["id"]
    if stage == "execute":
        response = admin_client.post(f"/api/ontology/operation-runs/{run_id}/approve")
        assert response.status_code == 200, response.text
    before = dict(db_session.get(Entity, uuid.UUID(body["target_entity_id"])).properties or {})
    account.status = "revoked"
    db_session.add(account)
    db_session.commit()
    response = admin_client.post(f"/api/ontology/operation-runs/{run_id}/{stage}")
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "connection_required"
    db_session.expire_all()
    run = db_session.get(OntologyOperationRun, uuid.UUID(run_id))
    assert run.status == ("approved" if stage == "execute" else "pending_approval")
    assert (
        dict(db_session.get(Entity, uuid.UUID(body["target_entity_id"])).properties or {}) == before
    )


def test_changing_account_requires_review_and_retains_inputs(
    admin_client, db_session, project, admin_user
):
    first, _ = account_connection(
        db_session, project, admin_user, actions=["quickbooks.Purchase.create"]
    )
    second, _ = account_connection(
        db_session, project, admin_user, actions=["quickbooks.Purchase.create"]
    )
    body = {**proposal(db_session, project, admin_user), "connector_id": str(first.id)}
    created = admin_client.post("/api/ontology/operation-runs", json=body)
    assert created.status_code == 201, created.text
    run_id = created.json()["id"]
    assert admin_client.post(f"/api/ontology/operation-runs/{run_id}/approve").status_code == 200
    changed = admin_client.patch(
        f"/api/ontology/operation-runs/{run_id}/connection", json={"connector_id": str(second.id)}
    )
    assert changed.status_code == 200, changed.text
    data = changed.json()
    assert data["status"] == "pending_approval"
    assert data["parameters"] == body["parameters"]
    assert data["result"]["config"]["connector_id"] == str(second.id)
    assert data["approved_by"] is None
    assert admin_client.post(f"/api/ontology/operation-runs/{run_id}/execute").status_code == 403


def test_dependency_cannot_be_hidden_behind_local_only_adapter(db_session, project, admin_user):
    from backend.modules.ontology.operations.errors import OperationValidationError

    _seed_entity(db_session, project)
    with pytest.raises(OperationValidationError, match="local-only"):
        create_operation_type(
            db_session,
            project=project,
            name="send_remote",
            display_name="Send remote",
            target_entity_type="church",
            execution_adapter="noop",
            adapter_config={"connection": {"connector_type": "google_drive", "actions": ["read"]}},
            actor_id=admin_user.id,
        )


def test_generic_node_dependency_blocks_before_dispatch(db_session, project, admin_user):
    node = SimpleNamespace(
        node_type="agent_run",
        config={"connection": {"connector_type": "google_drive", "actions": ["read"]}},
    )
    with pytest.raises(ConnectionRequired) as failure:
        check_node_connection(
            db_session,
            project=project,
            node=node,
            actor_id=admin_user.id,
            run=SimpleNamespace(trigger_reason="schedule"),
            run_node=Mock(),
        )
    assert failure.value.detail["connection"]["connector_type"] == "google_drive"
    assert failure.value.detail["connection"]["background"] is True


def test_declared_permissions_cannot_weaken_builtin_write():
    from backend.modules.ontology.operations.connections import operation_connection_requirement

    requirement = operation_connection_requirement(
        SimpleNamespace(
            execution_adapter="connector_write",
            adapter_config={
                "connector_type": "quickbooks",
                "record_type": "Purchase",
                "operation": "create",
                "connection": {"connector_type": "quickbooks", "actions": ["read"]},
            },
        )
    )
    assert set(requirement.actions) == {"read", "quickbooks.Purchase.create"}


def test_worker_revocation_never_dispatches_or_applies_effects(
    admin_client, db_session, project, admin_user, monkeypatch
):
    from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
    from backend.modules.ontology.operations import execution_worker

    connector, account = account_connection(
        db_session, project, admin_user, actions=["quickbooks.Purchase.create"]
    )
    body = {**proposal(db_session, project, admin_user), "connector_id": str(connector.id)}
    created = admin_client.post("/api/ontology/operation-runs", json=body)
    assert created.status_code == 201, created.text
    run = db_session.get(OntologyOperationRun, uuid.UUID(created.json()["id"]))
    run.status = "executing"
    run.executed_by = admin_user.id
    execution = OntologyOperationExecution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        operation_run_id=run.id,
        adapter="quickbooks",
    )
    db_session.add(run)
    db_session.add(execution)
    db_session.commit()
    claim = execution_worker.claim_operation_execution(db_session, execution_id=execution.id)
    db_session.commit()
    account.status = "revoked"
    db_session.add(account)
    db_session.commit()
    dispatch = Mock(side_effect=AssertionError("External write must not run"))
    monkeypatch.setattr(execution_worker, "_executor", lambda adapter: dispatch)
    execution_worker.execute_claimed_operation(
        db_session,
        execution_id=execution.id,
        lease_token=claim.lease_token,
        lease_check=lambda: None,
        prepare_terminalization=lambda: None,
    )
    db_session.refresh(run)
    db_session.refresh(execution)
    assert run.status == "failed"
    assert run.result["connection_required"]["code"] == "connection_required"
    assert run.parameters == body["parameters"]
    assert execution.status == "failed"
    dispatch.assert_not_called()


def test_connection_repair_rejects_a_different_project(
    admin_client, db_session, project, admin_user
):
    from backend.models.projects.projects import Project

    connector, _ = account_connection(
        db_session, project, admin_user, actions=["quickbooks.Purchase.create"]
    )
    body = {**proposal(db_session, project, admin_user), "connector_id": str(connector.id)}
    created = admin_client.post("/api/ontology/operation-runs", json=body)
    assert created.status_code == 201, created.text
    other = Project(name="Other", owner_id=admin_user.id, tenant_id=project.tenant_id)
    db_session.add(other)
    db_session.commit()
    foreign, _ = account_connection(
        db_session, other, admin_user, actions=["quickbooks.Purchase.create"]
    )
    url = f"/api/ontology/operation-runs/{created.json()['id']}/connection"
    assert (
        admin_client.patch(
            url, params={"project_id": str(other.id)}, json={"connector_id": str(connector.id)}
        ).status_code
        == 404
    )
    assert admin_client.patch(url, json={"connector_id": str(foreign.id)}).status_code == 404
    db_session.expire_all()
    run = db_session.get(OntologyOperationRun, uuid.UUID(created.json()["id"]))
    assert run.result["config"]["connector_id"] == str(connector.id)


def test_rules_require_unattended_consent(admin_client, db_session, project, admin_user):
    # A shared login whose owner has not allowed unattended use. (A rule acting as
    # the owner of a personal login runs; that is the owner's own automation.)
    connector, account = account_connection(
        db_session, project, admin_user, actions=["quickbooks.Purchase.create"]
    )
    share_without_unattended_use(db_session, account, project)
    body = {
        **proposal(db_session, project, admin_user),
        "connector_id": str(connector.id),
        "proposed_by_kind": "operational_rule",
    }
    response = admin_client.post("/api/ontology/operation-runs", json=body)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["connection"]["background"] is True


def test_rule_records_missing_connection_without_retrying(db_session, project, admin_user):
    from backend.models.knowledge.entities import Entity
    from backend.models.knowledge.operational_rules import OperationalRule, OperationalRuleFiring
    from backend.modules.ontology.rules.evaluate import evaluate_rule

    body = proposal(db_session, project, admin_user)
    entity = db_session.get(Entity, uuid.UUID(body["target_entity_id"]))
    rule = OperationalRule(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Post on schedule",
        entity_type="church",
        trigger_kind="state_entered",
        trigger_config={"state": "drafting"},
        operation_type_id=uuid.UUID(body["operation_type_id"]),
        parameter_bindings={"record": {"literal": body["parameters"]["record"]}},
        effect_kind="execute_operation",
        enabled=True,
        created_by=admin_user.id,
    )
    db_session.add(rule)
    db_session.flush()
    result = evaluate_rule(
        db_session,
        rule=rule,
        entity=entity,
        occurrence_key="missing-account",
        actor_id=admin_user.id,
    )
    db_session.flush()
    assert not result.fired
    firing = db_session.get(OperationalRuleFiring, result.firing_id)
    assert firing.status == "skipped"
    assert firing.error == "Connect an account before running this rule."
    assert result.reason == firing.error
    assert firing.operation_run_id is None


def test_stopped_connection_names_itself_and_who_can_restart_it(db_session, project, admin_user):
    from backend.core.connectors.security.requirements import (
        ConnectionRequirement,
        require_step_connection,
    )

    connector, _account = account_connection(db_session, project, admin_user, background=True)
    connector.status = "error"
    connector.last_error_kind = "schema_mismatch"
    db_session.add(connector)
    db_session.commit()

    with pytest.raises(ConnectionRequired) as failure:
        require_step_connection(
            db_session,
            requirement=ConnectionRequirement(connector_type="quickbooks", background=True),
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=admin_user.id,
            connector_id=connector.id,
        )

    message = failure.value.detail["message"]
    assert message.startswith("Chosen company is stopped by the error from its last sync.")
    assert f"Ask its owner, {admin_user.display_name}, to open the connection" in message
    assert "Connect an account" not in message
