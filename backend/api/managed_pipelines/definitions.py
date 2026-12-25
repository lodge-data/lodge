"""Definition and graph routes for managed-pipeline admin APIs.

Thin router aggregator: route handlers live in the submodules below, grouped
by concern (definition CRUD/lifecycle, graph/preview reads, agent tasks, and
destructive node-output purge). Function authoring belongs to the ontology API.
This module
re-exports every symbol that is imported from it elsewhere in the codebase.
"""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.managed_pipelines.agent_tasks import (
    WorkflowAgentTaskCreate,
    WorkflowAgentTaskUpdate,
    _agent_task_read,
    create_agent_task,
    get_agent_task,
    list_project_agent_tasks,
    update_agent_task,
)
from backend.api.managed_pipelines.agent_tasks import router as agent_tasks_router
from backend.api.managed_pipelines.definition_compute_estimate import (
    router as definition_compute_estimate_router,
)
from backend.api.managed_pipelines.definition_crud import (
    _close_workflow_automation_workspace_refs,
    add_connector_downstream_transform,
    create_definition,
    delete_definition,
    get_definition,
    list_definition_versions,
    list_definitions,
    list_node_types,
    patch_definition,
    pause_definition,
    resume_definition,
)
from backend.api.managed_pipelines.definition_crud import router as definition_crud_router
from backend.api.managed_pipelines.graph_preview import get_definition_graph, preview_definition_run
from backend.api.managed_pipelines.graph_preview import router as graph_preview_router
from backend.api.managed_pipelines.node_outputs import _coerce_uuid_or_none, purge_node_outputs
from backend.api.managed_pipelines.node_outputs import router as node_outputs_router

router = APIRouter()
for _sub_router in (
    definition_crud_router,
    definition_compute_estimate_router,
    graph_preview_router,
    agent_tasks_router,
    node_outputs_router,
):
    router.include_router(_sub_router)

__all__ = [
    "WorkflowAgentTaskCreate",
    "WorkflowAgentTaskUpdate",
    "_agent_task_read",
    "_close_workflow_automation_workspace_refs",
    "_coerce_uuid_or_none",
    "resume_definition",
    "add_connector_downstream_transform",
    "create_agent_task",
    "create_definition",
    "delete_definition",
    "get_agent_task",
    "get_definition",
    "get_definition_graph",
    "list_definition_versions",
    "list_definitions",
    "list_node_types",
    "list_project_agent_tasks",
    "patch_definition",
    "pause_definition",
    "preview_definition_run",
    "purge_node_outputs",
    "router",
    "update_agent_task",
]
