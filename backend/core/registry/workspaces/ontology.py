"""Ontology workspace module."""

from __future__ import annotations

from backend.core.agent.workspace_capabilities import get_capability_by_type
from backend.core.registry.modules import ToolContext, WorkspaceModule
from backend.core.registry.state_schemas import OntologyWorkspaceState
from backend.modules.assets.types import AssetKind, AssetModule


def _load_legacy_model() -> type:
    from backend.models.workspaces.ontology import OntologyWorkspace

    return OntologyWorkspace


def _load_project() -> type:
    from backend.models.projects.projects import Project

    return Project


def _resolve_project(session, workspace_id, user):
    from backend.modules.ontology.studio import resolve_studio_project

    return resolve_studio_project(session, workspace_id, user, "ontology.workspace.read").id


LEGACY_ONTOLOGY_VIEWS = AssetModule(
    kind=AssetKind.ONTOLOGY_WORKSPACE,
    table_name="ontology_workspaces",
    display_name="Data Map view",
    display_plural="Data Map views",
    icon="topology-star-3",
    is_project_scoped=True,
    route_template="/projects/{project_id}/ontology-studio/{asset_id}",
    model_loader=_load_legacy_model,
    owner_column="created_by",
    gallery_visible=False,
)


def _query_tool(ctx: ToolContext):
    from backend.core.agent.ontology_workspace import QueryOntologyWorkspaceTool

    return QueryOntologyWorkspaceTool(
        ctx.session_factory,
        ctx.project_id,
        user_id=ctx.user_id,
        auth_user=ctx.auth_user,
        fallback_workspace_id=ctx.fallback_workspace_id_for("ontology"),
    )


def _control_tool(ctx: ToolContext):
    if ctx.auth_user is None:
        return None
    from backend.core.agent.ontology_workspace import OntologyWorkspaceControlTool

    return OntologyWorkspaceControlTool(
        ctx.session_factory,
        ctx.project_id,
        conversation_id=ctx.conversation_id,
        auth_user=ctx.auth_user,
        user_id=ctx.user_id,
        fallback_workspace_id=ctx.fallback_workspace_id_for("ontology"),
    )


ONTOLOGY_WORKSPACE_MODULE = WorkspaceModule(
    kind=AssetKind.ONTOLOGY_STUDIO,
    table_name="projects",
    display_name="Data Map",
    display_plural="Data Map",
    icon="topology-star-3",
    is_project_scoped=False,
    route_template="/projects/{project_id}/ontology-studio/{asset_id}",
    model_loader=_load_project,
    name_column="name",
    creatable=False,
    gallery_visible=False,
    tab_name="Data Map",
    workspace_kind="ontology",
    workspace_type="ontology",
    capability=get_capability_by_type("ontology"),
    consumed_asset_kinds=frozenset({AssetKind.DOCUMENT, AssetKind.ENTITY}),
    produced_asset_kinds=frozenset(),
    state_schema=OntologyWorkspaceState,
    # No system-admin post-check: the Studio absorbed the Operations
    # workspace, whose Operate surfaces are worked by ordinary project
    # members. Project access is the gate, as it is for every other
    # project-scoped workspace kind.
    project_resolver=_resolve_project,
    query_tool_factory=_query_tool,
    control_tool_factories=(_control_tool,),
    hub_page_key="ontology",
    badge_color="violet",
)
