"""Referential readiness for the agent tasks a definition points at.

Agent tasks used to be born ``draft`` and required an approval before they
could run, so an agent could not self-authorize an autonomous task. Project
branches replaced that gate: an agent-authored task runs only inside the
branch it was authored in, and merging that branch to Main is the human
sign-off. What remains here is the check that every referenced task actually
exists and is not archived -- a dangling reference must fail loudly at run
start, not vanish mid-run.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Mapping, Optional

from sqlmodel import Session, col, select

from backend.models.automation import WorkflowAgentTask
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.enums import ManagedPipelineNodeType
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineConflictError,
    ManagedPipelineValidationError,
)
from backend.modules.managed_pipelines.validation.refs import coerce_uuid

if TYPE_CHECKING:
    from backend.modules.managed_pipelines.graph.execution import ExecutionNode

def agent_tasks_for_definition(
    session: Session,
    *,
    definition: ManagedPipelineDefinition,
    nodes_by_key: Optional[Mapping[str, "ExecutionNode"]] = None,
) -> list[WorkflowAgentTask]:
    """Every agent task referenced by the definition's active version.

    Raises when a referenced task does not exist in the definition's
    project - a dangling reference must fail loudly here, exactly as the
    operation walker does, not vanish from the result set.
    """

    if nodes_by_key is None:
        # Imported here, not at module top: snapshots pulls in
        # graph.execution, which imports managed_pipelines.service, which
        # imports definitions.service - and definitions.service imports
        # this module.
        import backend.modules.managed_pipelines.definitions.snapshots as _snapshots

        nodes_by_key = _snapshots.definition_nodes_by_key(
            session,
            definition,
            definition.active_version,
        )
    task_ids: set[uuid.UUID] = set()
    for node in nodes_by_key.values():
        if node.node_type != ManagedPipelineNodeType.AGENT_RUN.value:
            continue
        raw = node.config.get("agent_task_id")
        if raw:
            task_ids.add(coerce_uuid(raw, "agent_task_id"))
    if not task_ids:
        return []
    tasks = list(
        session.exec(
            select(WorkflowAgentTask)
            .where(WorkflowAgentTask.project_id == definition.project_id)
            .where(WorkflowAgentTask.tenant_id == definition.tenant_id)
            .where(col(WorkflowAgentTask.id).in_(task_ids))
        ).all()
    )
    if len(tasks) != len(task_ids):
        raise ManagedPipelineValidationError("agent_task_id references a missing agent task")
    return tasks


def ensure_agent_task_nodes_ready(
    session: Session,
    *,
    definition: ManagedPipelineDefinition,
    nodes_by_key: Optional[Mapping[str, "ExecutionNode"]] = None,
) -> None:
    """Fail at run start, by name, if a referenced agent task is archived.

    Without this the run reaches the agent node and dies there, where the
    operator gets nothing actionable.
    """

    archived = sorted(
        task.name
        for task in agent_tasks_for_definition(
            session, definition=definition, nodes_by_key=nodes_by_key
        )
        if task.archived_at is not None
    )
    if archived:
        raise ManagedPipelineConflictError("agent tasks are archived: " + ", ".join(archived))
