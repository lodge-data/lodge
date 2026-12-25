"""Video workspace registry module."""

from __future__ import annotations

from backend.core.agent.workspace_capabilities import get_capability_by_type
from backend.core.registry.modules import ToolContext, WorkspaceModule, make_project_resolver
from backend.core.registry.state_schemas import VideoWorkspaceState
from backend.modules.assets.types import AssetKind


def _load_model() -> type:
    from backend.models.video import VideoWorkspace

    return VideoWorkspace


def _query_tool(ctx: ToolContext):
    from backend.core.agent.video_workspace import QueryVideoWorkspaceTool

    return QueryVideoWorkspaceTool(
        ctx.session_factory,
        ctx.project_id,
        ctx.user_id,
        ctx.fallback_workspace_id_for("video"),
        ctx.auth_user,
    )


def _control_tool(ctx: ToolContext):
    if ctx.auth_user is None:
        return None
    from backend.core.agent.video_workspace import ControlVideoWorkspaceTool

    return ControlVideoWorkspaceTool(
        ctx.session_factory,
        ctx.project_id,
        ctx.user_id,
        ctx.fallback_workspace_id_for("video"),
        ctx.auth_user,
    )


VIDEO_WORKSPACE_MODULE = WorkspaceModule(
    kind=AssetKind.VIDEO_WORKSPACE,
    table_name="video_workspaces",
    display_name="Video Workspace",
    display_plural="Video Workspaces",
    icon="video-workspace",
    is_project_scoped=True,
    route_template="/projects/{project_id}/video-workspaces/{asset_id}",
    model_loader=_load_model,
    name_column="name",
    source_column="video_id",
    creatable=False,
    workspace_kind="video",
    workspace_type="video",
    capability=get_capability_by_type("video"),
    consumed_asset_kinds=frozenset({AssetKind.VIDEO}),
    produced_asset_kinds=frozenset(),
    mutating=False,
    state_schema=VideoWorkspaceState,
    project_resolver=make_project_resolver(
        _load_model,
        "Video workspace not found",
        AssetKind.VIDEO_WORKSPACE.value,
        "asset.read.metadata",
    ),
    query_tool_factory=_query_tool,
    control_tool_factories=(_control_tool,),
    hub_page_key="video",
    # Indigo, matching the Video Workspace mark. The Video asset keeps
    # violet; one shared color made the two kinds read alike in every
    # badge the manifest drives.
    badge_color="indigo",
)
