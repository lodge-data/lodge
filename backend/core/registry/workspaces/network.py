"""Network workspace module.

Network publications are polymorphic: a publication's ``source_id`` may
resolve to either ``NETWORK_MAPPING`` or ``NETWORK_WORKSPACE`` depending
on whether the workspace was mapping-backed at publish time. The
``produced_asset_kinds`` field captures both so lineage validation
accepts either form. Network has no generic snapshot recorder — its
publish path freezes the live state directly via the adapter.
"""

from __future__ import annotations

from typing import Any

from backend.core.agent.workspace_capabilities import get_capability_by_type
from backend.core.registry.modules import (
    ToolContext,
    WorkspaceModule,
    make_project_resolver,
)
from backend.core.registry.state_schemas import NetworkWorkspaceState
from backend.modules.assets.types import AssetKind


def _load_model() -> type:
    from backend.models.workspaces.network import NetworkWorkspace

    return NetworkWorkspace


def _publish_adapter():
    from backend.core.publishing.network import NetworkPublishAdapter

    return NetworkPublishAdapter()


def _embed_content(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "source_kind": payload.get("source_kind"),
        "nodes": payload.get("nodes", []),
        "edges": payload.get("edges", []),
        "stats": payload.get("stats"),
    }


def _query_tool(ctx: ToolContext):
    # Network's primary query tool is registered when the project has
    # entities — empty projects have nothing for the agent to query.
    if ctx.entity_count <= 0:
        return None
    from backend.core.agent.query_tools import QueryNetworkWorkspaceTool

    return QueryNetworkWorkspaceTool(ctx.conversation_id, ctx.session_factory)


def _control_workspace_tool(ctx: ToolContext):
    # Entity-graph control tool — needs entities to manipulate.
    if ctx.entity_count <= 0:
        return None
    from backend.core.agent.network_workspace.control_tool import ControlNetworkWorkspaceTool

    return ControlNetworkWorkspaceTool()


def _control_mapping_tool(ctx: ToolContext):
    # Mapping control tool — registered when the project has data
    # tables to bind, so users can build a network from CSVs even
    # before any entities exist.
    if not ctx.tables_meta:
        return None
    from backend.core.agent.network_mapping.tools import NetworkMappingControlTool

    return NetworkMappingControlTool(ctx.session_factory, ctx.project_id, ctx.tables_meta)


NETWORK_WORKSPACE_MODULE = WorkspaceModule(
    kind=AssetKind.NETWORK_WORKSPACE,
    table_name="network_workspaces",
    display_name="Network Workspace",
    display_plural="Network Workspaces",
    icon="share",
    is_project_scoped=True,
    route_template="/projects/{project_id}/network/workspaces/{asset_id}",
    model_loader=_load_model,
    name_column="name",
    creatable=True,
    workspace_kind="network",
    workspace_type="network",
    capability=get_capability_by_type("network"),
    consumed_asset_kinds=frozenset({AssetKind.ENTITY, AssetKind.NETWORK_MAPPING}),
    produced_asset_kinds=frozenset({AssetKind.NETWORK_MAPPING}),
    state_schema=NetworkWorkspaceState,
    project_resolver=make_project_resolver(
        _load_model,
        "Network workspace not found",
        AssetKind.NETWORK_WORKSPACE.value,
        "asset.read.metadata",
    ),
    publish_adapter_factory=_publish_adapter,
    embed_content_extractor=_embed_content,
    query_tool_factory=_query_tool,
    control_tool_factories=(_control_workspace_tool, _control_mapping_tool),
    hub_page_key="network",
    badge_color="blue",
)
