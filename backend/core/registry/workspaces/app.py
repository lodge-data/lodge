"""React app workspace module."""

from backend.core.agent.workspace_capabilities import get_capability_by_type
from backend.core.registry.modules import ToolContext, WorkspaceModule, make_project_resolver
from backend.core.registry.state_schemas import AppWorkspaceState
from backend.modules.assets.types import AssetKind


def _load_model() -> type:
    from backend.models.workspaces.app import AppWorkspace

    return AppWorkspace


def _query_tool(ctx: ToolContext):
    from backend.core.agent.app_workspace import QueryAppWorkspaceTool

    return QueryAppWorkspaceTool(
        ctx.session_factory,
        ctx.project_id,
        auth_user=ctx.auth_user,
        fallback_workspace_id=ctx.fallback_workspace_id_for("app"),
    )


def _control_tool(ctx: ToolContext):
    if ctx.auth_user is None:
        return None
    from backend.core.agent.app_workspace import ControlAppWorkspaceTool

    return ControlAppWorkspaceTool(
        ctx.session_factory,
        ctx.project_id,
        user_id=ctx.user_id,
        auth_user=ctx.auth_user,
        fallback_workspace_id=ctx.fallback_workspace_id_for("app"),
    )


APP_WORKSPACE_MODULE = WorkspaceModule(
    kind=AssetKind.APP_WORKSPACE,
    table_name="app_workspaces",
    display_name="App",
    display_plural="Apps",
    icon="code",
    is_project_scoped=True,
    route_template="/projects/{project_id}/apps/{asset_id}",
    model_loader=_load_model,
    name_column="name",
    owner_column="created_by",
    creatable=True,
    workspace_kind="app",
    workspace_type="app",
    capability=get_capability_by_type("app"),
    consumed_asset_kinds=frozenset({AssetKind.ENTITY}),
    produced_asset_kinds=frozenset(),
    state_schema=AppWorkspaceState,
    project_resolver=make_project_resolver(
        _load_model,
        "App workspace not found",
        AssetKind.APP_WORKSPACE.value,
        "app.read",
    ),
    query_tool_factory=_query_tool,
    control_tool_factories=(_control_tool,),
    hub_page_key="app",
    badge_color="cyan",
)

__all__ = ["APP_WORKSPACE_MODULE"]
