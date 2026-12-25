"""Project-singleton Model Workspace module."""

from __future__ import annotations

import uuid

from fastapi import HTTPException, status

from backend.core.agent.workspace_capabilities import get_capability_by_type
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import resolve_project_authz
from backend.core.registry.modules import ToolContext, WorkspaceModule
from backend.core.registry.state_schemas import ModelStudioState
from backend.modules.assets.types import AssetKind


def _load_model() -> type:
    from backend.models.projects.projects import Project

    return Project


def _resolve_project(session, workspace_id: uuid.UUID, user: AuthUser) -> uuid.UUID:
    from backend.models.projects.projects import Project

    project = session.get(Project, workspace_id)
    authz = resolve_project_authz(session, workspace_id, user)
    if project is None or authz is None or not authz.can("model.read"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Model workspace not found",
        )
    return project.id


def _control_tool(ctx: ToolContext):
    if ctx.auth_user is None:
        return None
    from backend.core.agent.model_inference_tool import InferModelTool

    return InferModelTool(
        ctx.session_factory,
        ctx.project_id,
        user_id=ctx.user_id,
        auth_user=ctx.auth_user,
    )


MODEL_STUDIO_MODULE = WorkspaceModule(
    kind=AssetKind.MODEL_STUDIO,
    table_name="projects",
    display_name="Model Workspace",
    display_plural="Model Workspaces",
    icon="cpu-chip",
    # This virtual singleton is backed by the project row itself. The project
    # selects the workspace; individual model assets carry branch scope.
    is_project_scoped=False,
    route_template="/projects/{project_id}/models?workspace_id={asset_id}",
    model_loader=_load_model,
    name_column="name",
    creatable=False,
    gallery_visible=False,
    workspace_kind="model_studio",
    workspace_type="model_studio",
    capability=get_capability_by_type("model_studio"),
    consumed_asset_kinds=frozenset({AssetKind.DATATABLE, AssetKind.MODEL}),
    produced_asset_kinds=frozenset(),
    state_schema=ModelStudioState,
    project_resolver=_resolve_project,
    control_tool_factories=(_control_tool,),
    hub_page_key="model_studio",
    badge_color="indigo",
    tab_name="Models",
)

__all__ = ["MODEL_STUDIO_MODULE"]
