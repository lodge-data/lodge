"""Member-readable, read-only view of how an operation type is implemented.

A project member who can read operation types (``operation.type.read``, held
by an analyst, reviewer, or decision authority on a decision project) can
already see raw ``adapter_config`` and ``approval_policy`` through
``GET /operation-types``. What they cannot do is resolve those ids into the
function source or agent-task instructions the action actually runs, because
the function and agent-task admin routes gate on tenant-management
capabilities the member does not hold. These two routes fill that gap without
widening write access or exposing another project's functions or tasks.
"""

from __future__ import annotations

import uuid
from typing import Any, TypeVar

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.automation import Function, WorkflowAgentTask
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition

router = APIRouter()

Implementation = TypeVar("Implementation", Function, WorkflowAgentTask)


class OperationFunctionRead(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    source_code: str
    input_schema: list[dict[str, Any]]
    output_schema: list[dict[str, Any]]


class OperationAgentTaskRead(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    goal_prompt: str
    output_contract: dict[str, Any]


def _operation_type_or_404(
    session: Any, operation_type_id: uuid.UUID
) -> OntologyOperationTypeDefinition:
    operation_type = session.get(OntologyOperationTypeDefinition, operation_type_id)
    if operation_type is None:
        raise HTTPException(status_code=404, detail="operation type not found")
    return operation_type


def _implementation_or_none(
    session: Any,
    operation_type: OntologyOperationTypeDefinition,
    model: type[Implementation],
    config_key: str,
) -> Implementation | None:
    """The row ``adapter_config[config_key]`` names, if this operation type may show it.

    ``visible_scoped_row_or_none`` decides branch visibility (Main's rows plus
    the selected branch's own); the operation type's project and tenant must
    also own the row, so a config pointing elsewhere discloses nothing.
    """

    try:
        row_id = uuid.UUID(str((operation_type.adapter_config or {})[config_key]))
    except (KeyError, ValueError):
        return None
    row = visible_scoped_row_or_none(session, model, row_id)
    if (
        row is None
        or row.project_id != operation_type.project_id
        or row.tenant_id != operation_type.tenant_id
    ):
        return None
    return row


@router.get(
    "/operation-types/{operation_type_id}/function",
    response_model=OperationFunctionRead,
)
def get_operation_type_function(
    operation_type_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> OperationFunctionRead:
    """The function source behind a ``function``-adapter operation type."""

    with get_session() as session:
        operation_type = _operation_type_or_404(session, operation_type_id)
        verify_project_capability(session, operation_type.project_id, user, "operation.type.read")
        if operation_type.execution_adapter != "function":
            raise HTTPException(
                status_code=404, detail="operation type has no function implementation"
            )
        function = _implementation_or_none(session, operation_type, Function, "function_id")
        if function is None:
            raise HTTPException(status_code=404, detail="function not found")
        return OperationFunctionRead(
            id=function.id,
            name=function.name,
            description=function.description,
            source_code=function.source_code,
            input_schema=function.input_schema,
            output_schema=function.output_schema,
        )


@router.get(
    "/operation-types/{operation_type_id}/agent-task",
    response_model=OperationAgentTaskRead,
)
def get_operation_type_agent_task(
    operation_type_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> OperationAgentTaskRead:
    """The reusable agent task's full instructions behind an ``agent_task`` operation type."""

    with get_session() as session:
        operation_type = _operation_type_or_404(session, operation_type_id)
        verify_project_capability(session, operation_type.project_id, user, "operation.type.read")
        if operation_type.execution_adapter != "agent_task":
            raise HTTPException(
                status_code=404, detail="operation type has no agent task implementation"
            )
        task = _implementation_or_none(session, operation_type, WorkflowAgentTask, "agent_task_id")
        if task is None:
            raise HTTPException(status_code=404, detail="agent task not found")
        return OperationAgentTaskRead(
            id=task.id,
            name=task.name,
            description=task.description,
            goal_prompt=task.goal_prompt,
            output_contract=task.output_contract,
        )


__all__ = ["router"]
