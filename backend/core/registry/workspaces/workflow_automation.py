"""Workflow automation workspace module."""

from __future__ import annotations

from backend.core.agent.workspace_capabilities import get_capability_by_type
from backend.core.registry.modules import ToolContext, WorkspaceModule, make_project_resolver
from backend.core.registry.state_schemas import WorkflowAutomationState
from backend.modules.assets.types import AssetKind


def _load_model() -> type:
    from backend.models.pipelines.definitions import ManagedPipelineDefinition

    return ManagedPipelineDefinition


def _query_tool(ctx: ToolContext):
    from backend.core.agent.workflow_automation import QueryWorkflowAutomationTool

    return QueryWorkflowAutomationTool(
        ctx.session_factory,
        ctx.project_id,
        user=ctx.auth_user,
        conversation_id=ctx.conversation_id,
        fallback_workspace_id=ctx.fallback_workspace_id_for("workflow_automation"),
    )


def _control_tool(ctx: ToolContext):
    if ctx.auth_user is None:
        return None
    from backend.core.agent.workflow_automation import WorkflowAutomationControlTool

    return WorkflowAutomationControlTool(
        ctx.session_factory,
        ctx.project_id,
        ctx.conversation_id,
        ctx.auth_user,
        fallback_workspace_id=ctx.fallback_workspace_id_for("workflow_automation"),
    )


WORKFLOW_AUTOMATION_MODULE = WorkspaceModule(
    kind=AssetKind.WORKFLOW_AUTOMATION,
    table_name="managed_pipeline_definitions",
    display_name="Pipeline",
    display_plural="Pipelines",
    icon="git-branch",
    is_project_scoped=True,
    route_template="/projects/{project_id}/automations/{asset_id}",
    model_loader=_load_model,
    name_column="name",
    owner_column="owner_id",
    creatable=True,
    workspace_kind="workflow_automation",
    workspace_type="workflow_automation",
    capability=get_capability_by_type("workflow_automation"),
    consumed_asset_kinds=frozenset({AssetKind.CONNECTOR, AssetKind.DATATABLE, AssetKind.DOCUMENT}),
    produced_asset_kinds=frozenset(
        {AssetKind.DATATABLE, AssetKind.DOCUMENT, AssetKind.WORKFLOW_AUTOMATION}
    ),
    state_schema=WorkflowAutomationState,
    project_resolver=make_project_resolver(
        _load_model,
        "Pipeline not found",
        AssetKind.WORKFLOW_AUTOMATION.value,
        "pipeline.automation.manage",
    ),
    query_tool_factory=_query_tool,
    control_tool_factories=(_control_tool,),
    hub_page_key="workflow_automation",
    badge_color="green",
)
