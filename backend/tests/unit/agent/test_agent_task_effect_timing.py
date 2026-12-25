"""An agent action's findings have to reach the object it was run against.

``agent_task`` is the adapter that asks a model a question about one object.
Its answer used to have nowhere governed to land: the text went to
``run.result`` while ``effect_schema`` renders exclusively from
``run.parameters``, and the effects ran BEFORE the adapter besides, so the
schema was rendered against parameters the agent had not established yet. An
action defined with effects wrote nothing, reported success, and left the
object untouched.

These tests pin the three halves of the fix: the effects wait for the agent,
what the agent reports is what they render, and an agent that reported nothing
cannot blank the object by omission.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.agent_execution import execute_operation_agent_task
from backend.modules.ontology.operations.agent_result import (
    REPORTED_PARAMETERS_KEY,
    record_agent_operation_result,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.tests.support.alert_seed_helpers import operational_facility_type

pytestmark = pytest.mark.unit

_PARAMETER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "vendor_name": {"type": "string"},
        "total": {"type": "number"},
    },
}

_EFFECTS: dict[str, Any] = {
    "version": 1,
    "effects": [
        {
            "kind": "update_target_properties",
            "properties": {
                "vendor_name": {"parameter": "vendor_name"},
                "total": {"parameter": "total"},
            },
        }
    ],
}


def _agent_run(
    session: Session,
    project: Project,
    actor_id,
    monkeypatch,
    *,
    effect_schema: dict[str, Any] | None = None,
    parameter_schema: dict[str, Any] | None = None,
):
    operational_facility_type(session, project, name="agent_target")
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="agent_target",
        canonical_name="Unread document",
        properties={},
    )
    session.add(target)
    session.flush()
    operation = create_operation_type(
        session,
        project=project,
        name="read_the_document",
        display_name="Read the document",
        target_entity_type="agent_target",
        parameter_schema=_PARAMETER_SCHEMA if parameter_schema is None else parameter_schema,
        allowed_source_states=["running"],
        resulting_state="stuck",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="agent_task",
        adapter_config={"agent_task_id": str(uuid.uuid4())},
        effect_schema=_EFFECTS if effect_schema is None else effect_schema,
        actor_id=actor_id,
    )
    run = create_operation_run(
        session,
        operation_type=operation,
        target_entity=target,
        actor_id=actor_id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    monkeypatch.setattr(
        "backend.modules.ontology.operations.worker_dispatch.schedule_operation_worker",
        lambda *_args, **_kwargs: None,
    )
    execute_operation_run(
        session,
        run=run,
        actor_id=actor_id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    session.commit()
    session.refresh(target)
    session.refresh(run)
    return operation, target, run


def _agent_reports(monkeypatch, values: dict[str, Any] | None) -> None:
    """Stand in for the agent, which reports through the tool in its own session."""

    def fake_invoke(session, *, run, operation_type, sink):
        if values is not None:
            record_agent_operation_result(
                session,
                run=run,
                operation_type=operation_type,
                values=values,
            )
        return {"final_text": "done", "events": []}

    monkeypatch.setattr(
        "backend.modules.ontology.operations.agent_invocation.invoke_agent_task_for_operation",
        fake_invoke,
    )


def test_agent_task_effects_wait_for_the_agent(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """Dispatch must not render the schema. Nothing is known yet."""

    _operation, target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)

    assert target.properties == {}
    assert run.result["graph_effects"] == {"applied": [], "deferred": True}


def test_what_the_agent_reports_is_what_the_effects_write(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    _operation, target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)
    _agent_reports(monkeypatch, {"vendor_name": "Harbor Hardware", "total": 184.72})

    execute_operation_agent_task(db_session, run_id=run.id)
    db_session.commit()
    db_session.refresh(target)
    db_session.refresh(run)

    assert run.status == "succeeded"
    assert target.properties["vendor_name"] == "Harbor Hardware"
    assert target.properties["total"] == 184.72
    assert run.parameters["vendor_name"] == "Harbor Hardware"
    assert run.result[REPORTED_PARAMETERS_KEY] == ["total", "vendor_name"]


def test_the_resulting_state_moves_only_after_the_agent_finishes(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    from backend.modules.ontology.operations.object_state import ensure_object_state

    _operation, target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)
    state = ensure_object_state(db_session, target, actor_kind="operation", actor_id=None)
    assert state.state == "running"

    _agent_reports(monkeypatch, {"vendor_name": "Harbor Hardware", "total": 184.72})
    execute_operation_agent_task(db_session, run_id=run.id)
    db_session.commit()
    db_session.refresh(state)

    assert state.state == "stuck"


def test_an_agent_that_reported_nothing_cannot_blank_the_target(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """The omission case, which is the dangerous one.

    Every key an effect declares renders, and an unreported parameter renders
    as None, so applying the schema for a silent agent would overwrite the
    object's properties with nulls -- a destructive write performed by an
    operation that established nothing.
    """

    _operation, target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)
    target.properties = {"vendor_name": "Known already"}
    db_session.add(target)
    db_session.commit()

    _agent_reports(monkeypatch, None)
    execute_operation_agent_task(db_session, run_id=run.id)
    db_session.commit()
    db_session.refresh(target)
    db_session.refresh(run)

    assert run.status == "failed"
    assert "report_operation_result" in (run.error or "")
    assert target.properties == {"vendor_name": "Known already"}


def test_a_partial_report_leaves_the_unreported_properties_alone(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """The case the silent-agent guard does NOT catch.

    An agent that establishes some of the fields reports those and omits the
    rest -- exactly what it is told to do. The guard sees a report and lets the
    effects run, and every binding an effect declares renders, so the omitted
    parameters would render as None and blank whatever the object already held.
    A partial reading must be a partial write, not a partial wipe.
    """

    _operation, target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)
    target.properties = {"vendor_name": "Known from the source system", "total": 12.5}
    db_session.add(target)
    db_session.commit()

    _agent_reports(monkeypatch, {"total": 184.72})
    execute_operation_agent_task(db_session, run_id=run.id)
    db_session.commit()
    db_session.refresh(target)
    db_session.refresh(run)

    assert run.status == "succeeded"
    assert target.properties["total"] == 184.72
    assert target.properties["vendor_name"] == "Known from the source system"


def test_a_parameter_reported_as_null_still_clears_the_property(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """Omitted and null are different instructions and must stay different.

    Dropping unsupplied bindings must not also drop a deliberate clear, or
    there would be no way to empty a property through an operation at all.

    Clearing requires the parameter to declare itself nullable. A plain
    ``{"type": "string"}`` rejects null, which is the schema doing its job: an
    author who wants a clearable field says so.
    """

    _operation, target, run = _agent_run(
        db_session,
        project,
        admin_user.id,
        monkeypatch,
        parameter_schema={
            "type": "object",
            "properties": {
                "vendor_name": {"type": ["string", "null"]},
                "total": {"type": "number"},
            },
        },
    )
    target.properties = {"vendor_name": "Wrong vendor", "total": 12.5}
    db_session.add(target)
    db_session.commit()

    _agent_reports(monkeypatch, {"vendor_name": None, "total": 184.72})
    execute_operation_agent_task(db_session, run_id=run.id)
    db_session.commit()
    db_session.refresh(target)

    assert target.properties["total"] == 184.72
    assert target.properties["vendor_name"] is None


def test_a_retry_cannot_borrow_the_previous_attempts_report(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """The report is scoped to one attempt.

    ``report_operation_result`` commits in its own session, so its record
    survives a rollback of everything else. Without clearing it when an attempt
    starts, a retry whose agent reported nothing would satisfy the guard on the
    previous attempt's record and apply its stale values.
    """

    _operation, target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)
    _agent_reports(monkeypatch, {"vendor_name": "First attempt", "total": 1.0})
    execute_operation_agent_task(db_session, run_id=run.id)
    db_session.commit()

    run.status = "executing"
    db_session.add(run)
    db_session.commit()

    _agent_reports(monkeypatch, None)
    execute_operation_agent_task(db_session, run_id=run.id)
    db_session.commit()
    db_session.refresh(run)

    assert run.status == "failed"
    assert "report_operation_result" in (run.error or "")


def test_an_agent_action_with_no_effects_still_succeeds(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """Declaring no effects is a legitimate action, not a silent one."""

    _operation, _target, run = _agent_run(
        db_session, project, admin_user.id, monkeypatch, effect_schema={}
    )
    _agent_reports(monkeypatch, None)

    execute_operation_agent_task(db_session, run_id=run.id)
    db_session.commit()
    db_session.refresh(run)

    assert run.status == "succeeded"


def test_reported_values_are_validated_against_the_parameter_schema(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    operation, _target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)

    with pytest.raises(OperationValidationError):
        record_agent_operation_result(
            db_session,
            run=run,
            operation_type=operation,
            values={"total": "one hundred and eighty four dollars"},
        )


def test_an_agent_cannot_report_outside_the_declared_parameters(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """The report is bounded by the operation's own parameter surface.

    ``parameter_is_readonly`` refuses a name the schema does not declare as
    well as one marked readonly, so an agent cannot widen the operation by
    reporting a field its author never put in the contract, and cannot
    overwrite a value an operator was not permitted to edit either.
    """

    operation, _target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)

    with pytest.raises(OperationValidationError):
        record_agent_operation_result(
            db_session,
            run=run,
            operation_type=operation,
            values={"invented_field": "not in the schema"},
        )


def test_a_finished_run_refuses_a_late_report(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    operation, _target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)
    run.status = "cancelled"
    db_session.add(run)
    db_session.flush()

    with pytest.raises(OperationValidationError):
        record_agent_operation_result(
            db_session,
            run=run,
            operation_type=operation,
            values={"vendor_name": "Too late"},
        )


def test_the_report_replaces_the_governed_operation_tools(
    db_session: Session, project: Project, admin_user
) -> None:
    """One declared write path, not two.

    An operation-bound agent writes through its own parameters and effects, so
    handing it propose/control as well would let the action's real writes
    happen outside the schema that is supposed to declare them.
    """

    from backend.modules.managed_pipelines.agent_task_runtime_tools import agent_task_tools

    def session_factory() -> Session:
        return Session(db_session.get_bind())

    bound = agent_task_tools(
        [],
        session_factory=session_factory,
        project_id=project.id,
        user_id=admin_user.id,
        auth_user=None,
        operation_run_id=uuid.uuid4(),
    )
    names = {tool.name() for tool in bound}
    assert "report_operation_result" in names
    assert "propose_ontology_operation" not in names
    assert "control_ontology_operation" not in names

    unbound = agent_task_tools(
        [],
        session_factory=session_factory,
        project_id=project.id,
        user_id=admin_user.id,
        auth_user=None,
    )
    unbound_names = {tool.name() for tool in unbound}
    assert "report_operation_result" not in unbound_names
    assert "propose_ontology_operation" in unbound_names


def test_the_report_tool_offers_the_operations_own_parameter_schema(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """The agent is shown the fields the action declares, not a free-form blob."""

    from backend.core.agent.operation_result_tool import ReportOperationResultTool

    _operation, _target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)

    def session_factory() -> Session:
        return Session(db_session.get_bind())

    tool = ReportOperationResultTool(
        session_factory,
        project.id,
        run_id=run.id,
        user_id=admin_user.id,
    )
    schema = tool.schema()
    assert schema["name"] == "report_operation_result"
    assert set(schema["parameters"]["properties"]) == {"vendor_name", "total"}
    assert tool.is_read_only() is False
    assert tool.mutation_kind({}) != "read"
    assert tool.preview({"vendor_name": "Harbor Hardware"}) is not None


def test_the_run_is_reloaded_before_the_agent_payload_is_merged(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """The stale-copy trap.

    ``report_operation_result`` commits in its own session. If the worker
    merged its agent payload onto the copy it already held, it would drop the
    record of what was reported, and the effects would then refuse to run on a
    run that did report.
    """

    operation, _target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)

    def fake_invoke(session, *, run, operation_type, sink):
        other = Session(db_session.get_bind())
        try:
            fresh = other.get(OntologyOperationRun, run.id)
            record_agent_operation_result(
                other,
                run=fresh,
                operation_type=other.get(type(operation_type), operation_type.id),
                values={"vendor_name": "Committed elsewhere", "total": 1.0},
            )
            other.commit()
        finally:
            other.close()
        return {"final_text": "done", "events": []}

    monkeypatch.setattr(
        "backend.modules.ontology.operations.agent_invocation.invoke_agent_task_for_operation",
        fake_invoke,
    )

    execute_operation_agent_task(db_session, run_id=run.id)
    db_session.commit()
    db_session.refresh(run)

    assert run.status == "succeeded"
    assert run.result[REPORTED_PARAMETERS_KEY] == ["total", "vendor_name"]
    assert run.result["agent_task"]["final_text"] == "done"


def test_the_agent_conversation_is_committed_before_the_agent_runs(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """The report tool writes in its own session and must see the conversation.

    Left flushed but uncommitted, the conversation was invisible to the tool,
    its provenance edge failed as a missing endpoint, and the agent's report
    was discarded after it had done all its work.
    """
    from backend.models.automation import WorkflowAgentTask
    from backend.modules.ontology.operations import agent_invocation

    operation, _target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="judge",
        goal_prompt="Judge the object.",
    )
    db_session.add(task)
    db_session.flush()
    operation.adapter_config = {"agent_task_id": str(task.id)}
    db_session.add(operation)
    db_session.flush()

    order: list[str] = []
    real_commit = db_session.commit

    def _commit() -> None:
        order.append("commit")
        real_commit()

    def _fake_run_agent_task(session, **_kwargs):
        order.append("agent")
        return {}

    monkeypatch.setattr(db_session, "commit", _commit)
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.agent_task_runtime._run_agent_task",
        _fake_run_agent_task,
    )
    agent_invocation.invoke_agent_task_for_operation(
        db_session, run=run, operation_type=operation, sink=None
    )
    assert order == ["commit", "agent"]


def test_an_empty_report_is_handed_back_to_the_agent(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """An agent that reports nothing must be told so, not silently accepted.

    Accepted, it ended the agent's turn and the run failed as if the agent had
    never reported at all.
    """
    operation, _target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)

    with pytest.raises(OperationValidationError, match="total, vendor_name"):
        record_agent_operation_result(db_session, run=run, operation_type=operation, values={})
    assert REPORTED_PARAMETERS_KEY not in (run.result or {})


def test_the_agent_is_given_its_tasks_goal(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """Without the goal the agent saw only a property dump and reported nothing."""
    from backend.models.automation import WorkflowAgentTask
    from backend.modules.ontology.operations import agent_invocation

    operation, target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="judge",
        goal_prompt="Read the invoice and report vendor_name and total.",
    )
    db_session.add(task)
    db_session.flush()
    operation.adapter_config = {"agent_task_id": str(task.id)}
    db_session.add(operation)
    db_session.flush()

    asked: list[str] = []

    def _fake_run_agent_task(session, **kwargs):
        asked.append(kwargs["question"])
        return {}

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.agent_task_runtime._run_agent_task",
        _fake_run_agent_task,
    )
    agent_invocation.invoke_agent_task_for_operation(
        db_session, run=run, operation_type=operation, sink=None
    )
    assert asked[0].startswith("Goal:\nRead the invoice and report vendor_name and total.")
    assert f"(id {target.id})" in asked[0]
