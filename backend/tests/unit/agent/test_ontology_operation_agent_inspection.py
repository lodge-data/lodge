"""Agent inspection coverage for governed ontology operation runs."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlmodel import Session

from backend.core.agent import permissions
from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.ontology_operation_control_tool import ControlOntologyOperationTool
from backend.core.agent.ontology_operation_inspection import WITHHELD_ERROR, inspect_operation_run
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.operation_progress import OperationProgress
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_run, create_operation_type
from backend.tests.support.asset_sharing_api import member
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_operation,
)

pytestmark = pytest.mark.usefixtures("acting_admin")


def _operation_run(session: Session, project: Project, admin_user):
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="room",
            display_name="Room",
            stratum="operational",
            operational_config={
                "enabled": True,
                "initial_state": "observed",
                "states": [{"name": "observed", "display_name": "Observed"}],
            },
        )
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="room",
        canonical_name="Observed room",
        properties={"quality": "measured"},
    )
    session.add(target)
    session.commit()
    session.refresh(target)
    operation_type = create_operation_type(
        session,
        project=project,
        name="rebuild_scene",
        display_name="Rebuild scene",
        target_entity_type="room",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        session,
        operation_type=operation_type,
        target_entity=target,
        parameters={"quality": "high"},
        source_refs=[{"kind": "entity", "id": str(target.id)}],
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    session.commit()
    session.refresh(run)
    return run


def test_inspect_is_a_context_free_read_with_progress_and_timestamps(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Agent operation branch",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    with project_branch_scope(branch.id):
        run = _operation_run(db_session, project, admin_user)
        progress = OperationProgress(
            tenant_id=project.tenant_id,
            project_id=project.id,
            operation_kind="ontology_operation",
            operation_id=run.id,
            status="running",
            stage="projecting",
            stages_completed=3,
            detail="Publishing typed entity geometry",
        )
        db_session.add(progress)
        db_session.commit()
        run_id = run.id

    tool = ControlOntologyOperationTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
    )

    assert tool.mutation_kind({"action": "inspect"}) == permissions.READ
    result = tool._execute_sync({"action": "inspect", "operation_run_id": str(run_id)})

    assert result["ok"] is True, result
    inspected = result["operation_run"]
    assert inspected["id"] == str(run_id)
    assert inspected["project_branch_id"] == str(branch.id)
    assert inspected["operation_name"] == "rebuild_scene"
    assert inspected["target_entity_name"] == "Observed room"
    assert inspected["progress_status"] == "running"
    assert inspected["progress_stage"] == "projecting"
    assert inspected["progress_stages_completed"] == 3
    assert inspected["progress_detail"] == "Publishing typed entity geometry"
    assert inspected["cancel_requested_at"] is None
    assert inspected["created_at"]
    assert inspected["updated_at"]

    with project_branch_scope(branch.id):
        executing = db_session.get(OntologyOperationRun, run_id)
        assert executing is not None
        executing.status = "executing"
        db_session.add(executing)
        db_session.commit()
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Cancel external operation",
    )
    db_session.add(conversation)
    db_session.commit()
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="test-codex-model",
            tool_name=tool.name(),
            tool_call_id="cancel-call",
            turn_index=1,
            user_id=admin_user.id,
        )
    )
    cancelled = tool._execute_sync({"action": "cancel", "operation_run_id": str(run_id)})
    assert cancelled["ok"] is True, cancelled
    assert cancelled["operation_run"]["status"] == "executing"
    assert cancelled["operation_run"]["cancel_requested_at"] is not None

    after_cancel = tool._execute_sync({"action": "inspect", "operation_run_id": str(run_id)})
    assert after_cancel["ok"] is True, after_cancel
    assert after_cancel["operation_run"]["cancel_requested_at"] is not None


def test_control_schema_exposes_single_run_inspection() -> None:
    tool = ControlOntologyOperationTool(lambda: None, project_id=uuid.uuid4())
    schema = tool.schema()

    assert "inspect" in schema["parameters"]["properties"]["action"]["enum"]
    assert "progress" in schema["description"]
    assert "inspect" in schema["parameters"]["properties"]["operation_run_id"]["description"]


def test_inspection_does_not_leak_outputs_of_an_agent_withheld_target(
    db_session: Session,
    project: Project,
    admin_user,
    normal_user,
) -> None:
    member(db_session, project, normal_user)
    run = _operation_run(db_session, project, admin_user)
    target = db_session.get(Entity, run.target_entity_id)
    assert target is not None
    target.canonical_name = "Sealed room"
    run.result = {"measured_material": "restricted composite"}
    run.error = "restricted composite could not be projected"
    run.parameters = {"material": "restricted composite"}
    run.source_refs = [{"kind": "restricted composite", "id": str(target.id)}]
    progress = OperationProgress(
        tenant_id=project.tenant_id,
        project_id=project.id,
        operation_kind="ontology_operation",
        operation_id=run.id,
        status="running",
        stage="projecting",
        detail="Measuring restricted composite",
    )
    db_session.add_all([target, run, progress])
    db_session.commit()
    db_session.refresh(run)
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_operation(db_session, defined, "entity", target.id, "agent", "staff")
    reader = AccessPrincipal("user", str(normal_user.id))

    with principal_scope(reader):
        inspected = inspect_operation_run(db_session, run)

    assert "Sealed room" not in repr(inspected)
    assert "restricted composite" not in repr(inspected)
    assert "target_entity_name" not in inspected
    assert inspected["parameters"] == {}
    assert inspected["policy_decision"] == {}
    assert inspected["result"] == {}
    assert inspected["error"] == WITHHELD_ERROR
    assert inspected["source_refs"] == []
    assert inspected["progress_detail"] is None

    grant_principal(db_session, defined, reader, "staff")
    with principal_scope(reader):
        granted = inspect_operation_run(db_session, run)
    assert granted["target_entity_name"] == "Sealed room"
    assert granted["parameters"] == {"material": "restricted composite"}


def test_list_and_inspect_require_operation_run_read_capability(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _operation_run(db_session, project, admin_user)
    monkeypatch.setattr(
        "backend.core.agent.ontology_operation_control_tool.resolve_project_authz",
        lambda *_args, **_kwargs: SimpleNamespace(capabilities=frozenset()),
    )
    tool = ControlOntologyOperationTool(session_factory, project.id, user_id=admin_user.id)

    listed = tool._execute_sync({"action": "list"})
    inspected = tool._execute_sync({"action": "inspect", "operation_run_id": str(run.id)})

    assert listed == {"ok": False, "error": "operation run read access denied"}
    assert inspected == {"ok": False, "error": "operation run read access denied"}
