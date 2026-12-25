"""Rule-triggered functions execute after their firing transaction commits."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.runtime import Claimed
from backend.models.automation import Function
from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
from backend.models.knowledge.ontology_operations import (
    OntologyOperationEvent,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.operations import (
    approve_operation_run,
    cancel_operation_run,
    execute_operation_run,
)
from backend.modules.ontology.operations.errors import (
    OperationPolicyError,
    OperationValidationError,
)
from backend.modules.ontology.operations.execution_reconciliation import (
    reconcile_operation_executions,
)
from backend.modules.ontology.operations.execution_worker import (
    claim_operation_execution,
    execute_claimed_operation,
    record_execution_failure,
)
from backend.modules.ontology.rules.evaluate import evaluate_rule
from backend.modules.ontology.rules.occurrence import state_entered_key
from backend.tests.unit.operations.test_operational_rules_core import _rule, _seed


def _function_rule(db_session, project, admin_user, *, requires_approval=False):
    entity = _seed(db_session, project)
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="score",
        source_code='def run(context):\n    return {"outputs": []}\n',
    )
    db_session.add(function)
    db_session.flush()
    rule = _rule(
        db_session,
        project,
        admin_user,
        effect_kind="execute_operation",
        approval_policy={
            "requires_approval": requires_approval,
            "allow_auto_execute": not requires_approval,
        },
        parameter_bindings={},
    )
    operation_type = db_session.get(OntologyOperationTypeDefinition, rule.operation_type_id)
    operation_type.execution_adapter = "function"
    operation_type.adapter_config = {"function_id": str(function.id)}
    db_session.add(operation_type)
    db_session.flush()
    evaluation = evaluate_rule(
        db_session,
        rule=rule,
        entity=entity,
        actor_id=admin_user.id,
        occurrence_key=state_entered_key(
            entity_id=entity.id, to_state="drafting", entered_at=datetime.now(timezone.utc)
        ),
    )
    return db_session.get(OntologyOperationRun, evaluation.operation_run_id)


def test_rule_function_runs_in_worker(db_session: Session, project, admin_user, monkeypatch):
    from backend.modules.ontology.operations import execution_run_kind

    monkeypatch.setattr(execution_run_kind, "dispatch_operation_execution", lambda **_: None)
    run = _function_rule(db_session, project, admin_user)
    execution = db_session.exec(
        select(OntologyOperationExecution).where(
            OntologyOperationExecution.operation_run_id == run.id
        )
    ).one()
    assert run.status == "executing"
    assert execution.status == "queued"
    db_session.commit()
    claim = claim_operation_execution(db_session, execution_id=execution.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    execute_claimed_operation(
        db_session,
        execution_id=execution.id,
        lease_token=claim.lease_token,
        lease_check=lambda: None,
        prepare_terminalization=lambda: None,
    )
    db_session.refresh(run)
    db_session.refresh(execution)
    assert run.status == "succeeded"
    assert run.result["adapter"] == "function"
    assert execution.status == "succeeded"


def test_rule_function_waits_for_approval_and_queues_after_execution_request(
    db_session: Session, project, admin_user, monkeypatch
):
    from backend.modules.ontology.operations import execution_run_kind

    monkeypatch.setattr(execution_run_kind, "dispatch_operation_execution", lambda **_: None)
    run = _function_rule(db_session, project, admin_user, requires_approval=True)
    assert run.status == "pending_approval"
    assert (
        db_session.exec(
            select(OntologyOperationExecution).where(
                OntologyOperationExecution.operation_run_id == run.id
            )
        ).first()
        is None
    )
    approve_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execution = db_session.exec(
        select(OntologyOperationExecution).where(
            OntologyOperationExecution.operation_run_id == run.id
        )
    ).one()
    assert run.status == "executing"
    assert execution.status == "queued"
    db_session.commit()
    claim = claim_operation_execution(db_session, execution_id=execution.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    execute_claimed_operation(
        db_session,
        execution_id=execution.id,
        lease_token=claim.lease_token,
        lease_check=lambda: None,
        prepare_terminalization=lambda: None,
    )
    db_session.refresh(run)
    assert run.status == "succeeded"


def test_queued_rule_function_can_be_cancelled(db_session, project, admin_user, monkeypatch):
    from backend.modules.ontology.operations import execution_run_kind

    monkeypatch.setattr(execution_run_kind, "dispatch_operation_execution", lambda **_: None)
    run = _function_rule(db_session, project, admin_user)
    cancel_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execution = db_session.exec(
        select(OntologyOperationExecution).where(
            OntologyOperationExecution.operation_run_id == run.id
        )
    ).one()
    assert run.status == "cancelled"
    assert execution.status == "cancelled"


def test_failed_queue_setup_does_not_leave_a_run_executing(
    db_session, project, admin_user, monkeypatch
):
    from backend.models.knowledge.operational_rules import OperationalRuleFiring
    from backend.modules.ontology.operations import worker_dispatch

    def fail_queue(*_args, **_kwargs):
        raise RuntimeError("queue setup failed")

    monkeypatch.setattr(worker_dispatch, "schedule_operation_worker", fail_queue)
    run = _function_rule(db_session, project, admin_user)
    db_session.flush()
    assert run.status == "approved"
    assert (
        db_session.exec(
            select(OntologyOperationExecution).where(
                OntologyOperationExecution.operation_run_id == run.id
            )
        ).first()
        is None
    )
    firing = db_session.exec(
        select(OperationalRuleFiring).where(OperationalRuleFiring.operation_run_id == run.id)
    ).one()
    assert firing.status == "failed"


def test_rule_function_rechecks_policy_before_worker_runs(
    db_session, project, admin_user, monkeypatch
):
    from backend.modules.ontology.operations import execution_run_kind

    monkeypatch.setattr(execution_run_kind, "dispatch_operation_execution", lambda **_: None)
    run = _function_rule(db_session, project, admin_user)
    execution = db_session.exec(
        select(OntologyOperationExecution).where(
            OntologyOperationExecution.operation_run_id == run.id
        )
    ).one()
    operation_type = db_session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    operation_type.approval_policy = {"requires_approval": True}
    db_session.add(operation_type)
    db_session.commit()
    claim = claim_operation_execution(db_session, execution_id=execution.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    with pytest.raises(OperationValidationError, match="operation changed while queued"):
        execute_claimed_operation(
            db_session,
            execution_id=execution.id,
            lease_token=claim.lease_token,
            lease_check=lambda: None,
            prepare_terminalization=lambda: None,
        )
    db_session.rollback()
    record_execution_failure(
        db_session,
        execution_id=execution.id,
        lease_token=claim.lease_token,
        message="operation requires approval",
    )
    db_session.refresh(run)
    db_session.refresh(execution)
    assert run.status == "failed"
    assert execution.status == "failed"
    from backend.models.knowledge.operational_rules import OperationalRuleFiring

    firing = db_session.exec(
        select(OperationalRuleFiring).where(OperationalRuleFiring.operation_run_id == run.id)
    ).one()
    assert firing.status == "failed"
    assert firing.error == "The action failed; inspect the operation run for details."


def test_rule_function_refuses_a_deactivated_executor(db_session, project, admin_user, monkeypatch):
    from backend.modules.ontology.operations import execution_run_kind

    monkeypatch.setattr(execution_run_kind, "dispatch_operation_execution", lambda **_: None)
    run = _function_rule(db_session, project, admin_user)
    execution = db_session.exec(
        select(OntologyOperationExecution).where(
            OntologyOperationExecution.operation_run_id == run.id
        )
    ).one()
    admin_user.is_active = False
    db_session.add(admin_user)
    db_session.commit()
    claim = claim_operation_execution(db_session, execution_id=execution.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    with pytest.raises(OperationPolicyError, match="active project member"):
        execute_claimed_operation(
            db_session,
            execution_id=execution.id,
            lease_token=claim.lease_token,
            lease_check=lambda: None,
            prepare_terminalization=lambda: None,
        )


def test_worker_rechecks_execute_capability(db_session, project, admin_user, monkeypatch):
    from types import SimpleNamespace

    from backend.modules.ontology.operations import execution_run_kind, rule_function_worker

    monkeypatch.setattr(execution_run_kind, "dispatch_operation_execution", lambda **_: None)
    run = _function_rule(db_session, project, admin_user)
    execution = db_session.exec(
        select(OntologyOperationExecution).where(
            OntologyOperationExecution.operation_run_id == run.id
        )
    ).one()
    db_session.commit()
    claim = claim_operation_execution(db_session, execution_id=execution.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    monkeypatch.setattr(
        rule_function_worker,
        "resolve_project_authz",
        lambda *_: SimpleNamespace(capabilities=frozenset({"operation.run.propose"})),
    )
    with pytest.raises(OperationPolicyError, match="operation.run.execute"):
        execute_claimed_operation(
            db_session,
            execution_id=execution.id,
            lease_token=claim.lease_token,
            lease_check=lambda: None,
            prepare_terminalization=lambda: None,
        )


def test_queued_rule_function_fails_when_executor_is_deactivated(
    db_session, project, admin_user, monkeypatch
):
    from backend.modules.ontology.operations import execution_run_kind

    monkeypatch.setattr(execution_run_kind, "dispatch_operation_execution", lambda **_: None)
    run = _function_rule(db_session, project, admin_user)
    execution = db_session.exec(
        select(OntologyOperationExecution).where(
            OntologyOperationExecution.operation_run_id == run.id
        )
    ).one()
    admin_user.is_active = False
    db_session.add(admin_user)
    db_session.commit()
    assert reconcile_operation_executions(db_session) == 1
    db_session.refresh(run)
    db_session.refresh(execution)
    assert run.status == execution.status == "failed"
    assert "active project member" in run.error
    from backend.models.knowledge.operational_rules import OperationalRuleFiring

    firing = db_session.exec(
        select(OperationalRuleFiring).where(OperationalRuleFiring.operation_run_id == run.id)
    ).one()
    assert firing.status == "failed"


def test_rule_function_refuses_an_executor_without_execute_capability(
    db_session, project, admin_user, monkeypatch
):
    from backend.modules.ontology.operations import execution_run_kind

    monkeypatch.setattr(execution_run_kind, "dispatch_operation_execution", lambda **_: None)
    run = _function_rule(db_session, project, admin_user, requires_approval=True)
    approve_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    with pytest.raises(OperationPolicyError, match="operation.run.execute"):
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=frozenset({"operation.run.propose"}),
        )
    assert run.status == "approved"
    assert (
        db_session.exec(
            select(OntologyOperationExecution).where(
                OntologyOperationExecution.operation_run_id == run.id
            )
        ).first()
        is None
    )


def test_rule_cannot_execute_any_action_with_propose_only_authority(
    db_session, project, admin_user
):
    from backend.models.knowledge.operational_rules import OperationalRuleFiring
    from backend.modules.ontology.rules.evaluate import _evaluate_rule
    from backend.tests.integration.access.test_operation_runs_access import _as
    from backend.tests.unit.operations.test_operational_rules_core import _TRIAGED

    entity = _seed(db_session, project)
    rule = _rule(
        db_session,
        project,
        admin_user,
        effect_kind="execute_operation",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        parameter_bindings={},
        effect_schema=_TRIAGED,
    )
    with _as(project, admin_user):
        result = _evaluate_rule(
            db_session,
            rule=rule,
            entity=entity,
            occurrence_key="no-execute",
            actor_id=admin_user.id,
            caller_capabilities=frozenset({"operation.run.propose"}),
        )
    assert result.firing_id is not None, result
    firing = db_session.get(OperationalRuleFiring, result.firing_id)
    assert firing.status == "failed"
    assert "operation.run.execute" in firing.error
    db_session.refresh(entity)
    assert "triage" not in (entity.properties or {})


def test_rule_function_refuses_changed_source(db_session, project, admin_user, monkeypatch):
    from backend.modules.ontology.operations import execution_run_kind

    monkeypatch.setattr(execution_run_kind, "dispatch_operation_execution", lambda **_: None)
    run = _function_rule(db_session, project, admin_user)
    execution = db_session.exec(
        select(OntologyOperationExecution).where(
            OntologyOperationExecution.operation_run_id == run.id
        )
    ).one()
    operation_type = db_session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    function = db_session.get(Function, uuid.UUID(operation_type.adapter_config["function_id"]))
    function.source_code = 'def run(context):\n    return {"outputs": [], "changed": True}\n'
    db_session.add(function)
    db_session.commit()
    claim = claim_operation_execution(db_session, execution_id=execution.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    with pytest.raises(OperationValidationError, match="function changed while queued"):
        execute_claimed_operation(
            db_session,
            execution_id=execution.id,
            lease_token=claim.lease_token,
            lease_check=lambda: None,
            prepare_terminalization=lambda: None,
        )


def test_cancelled_rule_function_recovers_after_worker_loss(
    db_session, project, admin_user, monkeypatch
):
    from backend.models.base import utcnow
    from backend.modules.ontology.operations import execution_run_kind

    monkeypatch.setattr(execution_run_kind, "dispatch_operation_execution", lambda **_: None)
    run = _function_rule(db_session, project, admin_user)
    execution = db_session.exec(
        select(OntologyOperationExecution).where(
            OntologyOperationExecution.operation_run_id == run.id
        )
    ).one()
    db_session.commit()
    claim = claim_operation_execution(db_session, execution_id=execution.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    cancel_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.commit()
    db_session.refresh(execution)
    execution.lease_expires_at = utcnow() - timedelta(minutes=5)
    db_session.add(execution)
    db_session.commit()
    assert reconcile_operation_executions(db_session) == 1
    db_session.refresh(run)
    assert run.status == "cancelled"
    assert run.cancel_requested_at is not None
    event = db_session.exec(
        select(OntologyOperationEvent).where(
            OntologyOperationEvent.operation_run_id == run.id,
            OntologyOperationEvent.kind == "cancelled",
        )
    ).one()
    assert event.actor_user_id == admin_user.id
