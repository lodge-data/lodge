"""Reusable agent task routes for managed-pipeline admin APIs."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import col, select

from backend.api.auth.tenant_capabilities import require_project_confined_tenant_capability
from backend.api.deps import get_session, parse_actor, verify_project_access
from backend.api.response_docs import OpenResponse
from backend.core.agent.prompt_sanitize import strip_workspace_context
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import (
    branch_scope_clause,
    current_project_branch_id,
    visible_scoped_row_or_none,
)
from backend.models.automation import WorkflowAgentTask
from backend.modules.managed_pipelines.agent_task_acceptance_criteria import (
    normalized_acceptance_criteria,
)
from backend.modules.project_branches.copy_on_write import (
    ensure_working_copy,
    record_working_copy_change,
)

router = APIRouter()


class WorkflowAgentTaskCreate(BaseModel):
    project_id: uuid.UUID
    name: str
    goal_prompt: str
    description: str | None = None
    stop_condition: str | None = None


class WorkflowAgentTaskUpdate(BaseModel):
    """Operator edits to a reusable agent task's instructions and contract."""

    goal_prompt: str | None = None
    description: str | None = None
    stop_condition: str | None = None
    output_contract: dict[str, Any] | None = None
    tool_policy: dict[str, Any] | None = None


class WorkflowAgentTaskRead(OpenResponse):
    """A reusable agent task as every agent-task route returns it."""

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str | None
    goal_prompt: str
    tool_policy: dict[str, Any]
    input_schema: list[dict[str, Any]]
    output_contract: dict[str, Any]
    stop_condition: str | None


def _agent_task_read(task: WorkflowAgentTask) -> dict[str, Any]:
    return {
        "id": str(task.id),
        "project_id": str(task.project_id),
        "name": task.name,
        "description": task.description,
        # Strip any legacy "[Workspace context]" block from rows written before
        # generation enforced clean goals.
        "goal_prompt": strip_workspace_context(task.goal_prompt),
        "tool_policy": task.tool_policy,
        "input_schema": task.input_schema,
        "output_contract": task.output_contract,
        "stop_condition": task.stop_condition,
    }


def _visible_task(task: WorkflowAgentTask | None) -> WorkflowAgentTask | None:
    if task is None:
        return None
    scope = current_project_branch_id()
    if task.project_branch_id not in {None, scope}:
        return None
    return task


@router.get("/agent-tasks", response_model=list[WorkflowAgentTaskRead])
def list_project_agent_tasks(
    project_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> list[dict[str, Any]]:
    """Every non-archived reusable agent task in the project - feeds the
    agent-step picker in the automation inspector."""

    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="pipeline.read")
        tasks = list(
            session.exec(
                select(WorkflowAgentTask)
                .where(WorkflowAgentTask.project_id == project.id)
                .where(WorkflowAgentTask.tenant_id == project.tenant_id)
                .where(col(WorkflowAgentTask.archived_at).is_(None))
                .where(branch_scope_clause(WorkflowAgentTask))
                .order_by(col(WorkflowAgentTask.name))
            ).all()
        )
        return [_agent_task_read(task) for task in tasks]


@router.post("/agent-tasks", response_model=WorkflowAgentTaskRead, status_code=201)
def create_agent_task(
    body: WorkflowAgentTaskCreate,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> dict[str, Any]:
    """Operator-authored agent task: goal in, task out. The agent chat is one
    author of tasks, not the only one."""

    name = body.name.strip()
    goal_prompt = body.goal_prompt.strip()
    if not name:
        raise HTTPException(status_code=422, detail="name cannot be empty")
    if not goal_prompt:
        raise HTTPException(status_code=422, detail="goal_prompt cannot be empty")
    actor_id = parse_actor(user)
    with get_session() as session:
        project = verify_project_access(session, body.project_id, user, capability="pipeline.read")
        existing = session.exec(
            select(WorkflowAgentTask)
            .where(WorkflowAgentTask.project_id == project.id)
            .where(WorkflowAgentTask.name == name)
            .where(col(WorkflowAgentTask.archived_at).is_(None))
            .where(branch_scope_clause(WorkflowAgentTask))
        ).first()
        if existing is not None:
            raise HTTPException(
                status_code=409,
                detail=f"an agent task named {name!r} already exists",
            )
        task = WorkflowAgentTask(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=current_project_branch_id(),
            name=name,
            description=(body.description or "").strip() or None,
            goal_prompt=goal_prompt,
            tool_policy={},
            input_schema=[],
            output_contract={
                "deliverable": name,
                "verification": "agent reports completion",
            },
            stop_condition=(body.stop_condition or "").strip() or None,
            created_by=actor_id,
        )
        session.add(task)
        session.flush()
        if current_project_branch_id() is not None:
            from backend.modules.project_branches.branches import record_branch_change

            record_branch_change(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                resource_kind="agent_task",
                resource_id=task.id,
                display_name=task.name,
                actor_id=actor_id,
            )
        session.commit()
        session.refresh(task)
        return _agent_task_read(task)


@router.get("/agent-tasks/{agent_task_id}", response_model=WorkflowAgentTaskRead)
def get_agent_task(
    agent_task_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> dict[str, Any]:
    """Read one reusable agent task's instructions and contract."""

    with get_session() as session:
        task = _visible_task(visible_scoped_row_or_none(session, WorkflowAgentTask, agent_task_id))
        if task is None or task.archived_at is not None:
            raise HTTPException(status_code=404, detail="Agent task not found")
        verify_project_access(session, task.project_id, user, capability="pipeline.read")
        return _agent_task_read(task)


@router.patch("/agent-tasks/{agent_task_id}", response_model=WorkflowAgentTaskRead)
def update_agent_task(
    agent_task_id: uuid.UUID,
    body: WorkflowAgentTaskUpdate,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> dict[str, Any]:
    """Edit a reusable agent task's goal, stop condition, and output contract."""

    with get_session() as session:
        task = _visible_task(visible_scoped_row_or_none(session, WorkflowAgentTask, agent_task_id))
        if task is None or task.archived_at is not None:
            raise HTTPException(status_code=404, detail="Agent task not found")
        verify_project_access(session, task.project_id, user, capability="pipeline.read")
        task = ensure_working_copy(
            session,
            task,
            resource_kind="agent_task",
            display_name=task.name,
            actor_id=parse_actor(user),
        )
        if body.goal_prompt is not None:
            prompt = body.goal_prompt.strip()
            if not prompt:
                raise HTTPException(status_code=422, detail="goal_prompt cannot be empty")
            task.goal_prompt = prompt
        if body.description is not None:
            task.description = body.description.strip() or None
        if body.stop_condition is not None:
            task.stop_condition = body.stop_condition.strip() or None
        if body.output_contract is not None:
            # Validate/normalize acceptance_criteria at write time so an
            # operator typo surfaces here as a 422, not as a failed future
            # scheduled run when the runtime gate fails closed on a contract
            # it cannot evaluate.
            contract = dict(body.output_contract)
            if "acceptance_criteria" in contract:
                try:
                    contract["acceptance_criteria"] = normalized_acceptance_criteria(
                        contract["acceptance_criteria"]
                    )
                except ValueError as exc:
                    raise HTTPException(
                        status_code=422,
                        detail=f"output_contract.{exc}",
                    ) from exc
            task.output_contract = contract
        if body.tool_policy is not None:
            task.tool_policy = body.tool_policy
        session.add(task)
        session.flush()
        if current_project_branch_id() is not None:
            record_working_copy_change(
                session,
                task,
                resource_kind="agent_task",
                display_name=task.name,
                change_type="updated",
            )
        session.commit()
        session.refresh(task)
        return _agent_task_read(task)
