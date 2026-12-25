"""A cancel request can race a function holding the operation row lock."""

import contextvars
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.principal_context import principal_scope
from backend.core.runtime import Claimed
from backend.models.access.users import User
from backend.models.automation import Function
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.events.bus import subscription
from backend.modules.ontology.operations import cancel_operation_run
from backend.modules.ontology.operations.execution_worker import (
    claim_operation_execution,
    execute_claimed_operation,
)
from backend.modules.ontology.rules.evaluate import evaluate_rule
from backend.modules.ontology.rules.occurrence import state_entered_key
from backend.tests.support.database_fixtures import FIXTURE_READER, ensure_fixture_reader
from backend.tests.unit.operations.test_operational_rules_core import _TRIAGED, _rule, _seed
from backend.tests.unit.pipelines.test_rule_function_worker import _function_rule


def test_rule_function_error_without_cancel_remains_an_error(
    db_session, project, admin_user, monkeypatch
):
    from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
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

    def fail(*_args, **_kwargs):
        raise ManagedPipelineValidationError("sandbox failed")

    monkeypatch.setattr(rule_function_worker, "execute_rule_function", fail)
    with pytest.raises(ManagedPipelineValidationError, match="sandbox failed"):
        execute_claimed_operation(
            db_session,
            execution_id=execution.id,
            lease_token=claim.lease_token,
            lease_check=lambda: None,
            prepare_terminalization=lambda: None,
        )


def test_running_rule_function_cancellation_discards_effects(engine, owner_engine, monkeypatch):
    from backend.modules.ontology.operations import execution_run_kind
    from backend.workers import runtime

    ensure_fixture_reader(owner_engine)
    monkeypatch.setattr(runtime, "get_session", lambda: Session(engine))
    monkeypatch.setattr(execution_run_kind, "dispatch_operation_execution", lambda **_: None)
    started, release = threading.Event(), threading.Event()
    monkeypatch.setattr(
        "backend.modules.ontology.operations.function_cancellation.get_session",
        lambda: Session(engine),
    )

    def slow_function(*_args, cancel_event=None, **_kwargs):
        from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError

        started.set()
        assert cancel_event is not None
        try:
            assert cancel_event.wait(15)
            raise ManagedPipelineValidationError("function execution cancelled")
        finally:
            release.set()

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.function_subprocess._run_function_subprocess",
        slow_function,
    )
    project_id = user_id = None
    with principal_scope(FIXTURE_READER):
        try:
            with Session(engine) as session:
                owner = User(
                    email=f"rule-worker-{uuid.uuid4()}@test.local",
                    display_name="Operator",
                    is_admin=True,
                )
                session.add(owner)
                session.flush()
                project = Project(name="Rule function cancellation", owner_id=owner.id)
                session.add(project)
                session.flush()
                project_id, user_id = project.id, owner.id
                entity = _seed(session, project)
                function = Function(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    name="slow",
                    source_code='def run(context):\n    return {"outputs": []}\n',
                )
                session.add(function)
                session.flush()
                rule = _rule(
                    session,
                    project,
                    owner,
                    effect_kind="execute_operation",
                    approval_policy={"requires_approval": False, "allow_auto_execute": True},
                    effect_schema=_TRIAGED,
                    parameter_bindings={},
                )
                operation = session.get(OntologyOperationTypeDefinition, rule.operation_type_id)
                operation.execution_adapter = "function"
                operation.adapter_config = {"function_id": str(function.id)}
                session.add(operation)
                session.flush()
                result = evaluate_rule(
                    session,
                    rule=rule,
                    entity=entity,
                    actor_id=owner.id,
                    occurrence_key=state_entered_key(
                        entity_id=entity.id,
                        to_state="drafting",
                        entered_at=datetime.now(timezone.utc),
                    ),
                )
                execution = session.exec(
                    select(OntologyOperationExecution).where(
                        OntologyOperationExecution.operation_run_id == result.operation_run_id
                    )
                ).one()
                execution_id, run_id, entity_id = execution.id, result.operation_run_id, entity.id
                session.commit()
            with Session(engine) as session:
                claim = claim_operation_execution(session, execution_id=execution_id)
                assert isinstance(claim, Claimed)
                session.commit()

            def work():
                with Session(engine) as session:
                    execute_claimed_operation(
                        session,
                        execution_id=execution_id,
                        lease_token=claim.lease_token,
                        lease_check=lambda: None,
                        prepare_terminalization=lambda: None,
                    )

            delivered = []
            with (
                subscription(lambda event: delivered.append((event.project_id, event.verb))),
                ThreadPoolExecutor(max_workers=1) as pool,
            ):
                future = pool.submit(contextvars.copy_context().run, work)
                assert started.wait(10)
                with Session(engine) as session:
                    session.execute(text("SET LOCAL lock_timeout = '2s'"))
                    run = session.get(OntologyOperationRun, run_id)
                    cancel_operation_run(
                        session,
                        run=run,
                        actor_id=user_id,
                        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
                    )
                    session.commit()
                with Session(engine) as session:
                    from backend.api.ontology.operations_context import _run_reads_with_context
                    from backend.core.agent.ontology_operation_inspection import (
                        inspect_operation_run,
                    )

                    run = session.get(OntologyOperationRun, run_id)
                    read = _run_reads_with_context(
                        session, [run], caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"]
                    )[0]
                    assert read.cancel_requested_at is not None
                    assert inspect_operation_run(session, run)["cancel_requested_at"] is not None
                assert release.wait(10), "cancellation did not reach the running sandbox"
                future.result(timeout=20)

            assert (project_id, "ontology.operation.succeeded") not in delivered

            with Session(engine) as session:
                run = session.get(OntologyOperationRun, run_id)
                execution = session.get(OntologyOperationExecution, execution_id)
                entity = session.get(Entity, entity_id)
                assert run.status == "cancelled"
                assert execution.status == "cancelled"
                assert "triage" not in (entity.properties or {})
                assert not session.exec(
                    select(DomainEvent).where(
                        DomainEvent.project_id == project_id,
                        DomainEvent.verb == "ontology.operation.succeeded",
                    )
                ).first()
        finally:
            release.set()
            if project_id is not None:
                with Session(engine) as session:
                    session.execute(
                        text("DELETE FROM domain_events WHERE project_id=:id"), {"id": project_id}
                    )
                    session.execute(text("DELETE FROM projects WHERE id=:id"), {"id": project_id})
                    session.execute(text("DELETE FROM users WHERE id=:id"), {"id": user_id})
                    session.commit()
