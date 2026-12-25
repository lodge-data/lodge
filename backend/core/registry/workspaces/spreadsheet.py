"""Spreadsheet workspace module.

Defines the spreadsheet-specific workspace contract and
identifiers. The registry-driven contract gives this workspace
free versioning + restore + snapshot UI + agent capability slots.

The registry wires the real Query/Control tools + their
capability. This was deliberately deferred until the tools had
real Univer-aware behaviour to avoid the agent loop calling
stubs that returned a misleading error dict.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.agent.workspace_capabilities import get_capability_by_type
from backend.core.registry.modules import (
    PUBLISH_CHECKPOINT_LABEL,
    ToolContext,
    WorkspaceMaterializationTarget,
    WorkspaceModule,
    make_project_resolver,
)
from backend.core.registry.state_schemas import SpreadsheetWorkspaceState
from backend.modules.assets.types import AssetKind


def _load_model() -> type:
    from backend.models.tables.spreadsheets import SpreadsheetWorkspace

    return SpreadsheetWorkspace


def _publish_adapter():
    from backend.core.publishing.spreadsheet import SpreadsheetPublishAdapter

    return SpreadsheetPublishAdapter()


def _materializer_factory():
    from backend.core.workspace_materialization.spreadsheet import materializer_factory

    return materializer_factory()


def _embed_content(payload: dict[str, Any]) -> dict[str, Any]:
    state_json = payload.get("state_json")
    return {
        "source_type": "spreadsheet",
        "name": payload.get("name"),
        "description": payload.get("description"),
        "data_source_kind": payload.get("data_source_kind"),
        "state_json": state_json if isinstance(state_json, dict) else {},
    }


def _snapshot_recorder(
    session: Session,
    source_id: uuid.UUID,
    actor_id: uuid.UUID | None,
):
    from backend.modules.versions import snapshot_spreadsheet_workspace

    return snapshot_spreadsheet_workspace(
        session,
        source_id,
        label=PUBLISH_CHECKPOINT_LABEL,
        actor_id=actor_id,
    )


def _query_tool(ctx: ToolContext):
    from backend.core.agent.spreadsheet import QuerySpreadsheetWorkspaceTool

    return QuerySpreadsheetWorkspaceTool(
        ctx.session_factory,
        ctx.project_id,
        ctx.user_id,
        fallback_workspace_id=ctx.fallback_workspace_id_for("spreadsheet"),
        auth_user=ctx.auth_user,
    )


def _control_tool(ctx: ToolContext):
    if ctx.auth_user is None:
        return None
    from backend.core.agent.spreadsheet import ControlSpreadsheetWorkspaceTool

    return ControlSpreadsheetWorkspaceTool(
        ctx.session_factory,
        ctx.project_id,
        ctx.user_id,
        fallback_workspace_id=ctx.fallback_workspace_id_for("spreadsheet"),
        auth_user=ctx.auth_user,
    )


SPREADSHEET_WORKSPACE_MODULE = WorkspaceModule(
    kind=AssetKind.SPREADSHEET_WORKSPACE,
    table_name="spreadsheet_workspaces",
    display_name="Spreadsheet",
    display_plural="Spreadsheets",
    icon="table-cells",
    is_project_scoped=True,
    route_template="/projects/{project_id}/spreadsheet/{asset_id}",
    model_loader=_load_model,
    name_column="name",
    creatable=True,
    workspace_kind="spreadsheet",
    workspace_type="spreadsheet",
    capability=get_capability_by_type("spreadsheet"),
    consumed_asset_kinds=frozenset({AssetKind.DATATABLE}),
    produced_asset_kinds=frozenset({AssetKind.DATATABLE}),
    mutating=True,
    materialization_targets=(
        WorkspaceMaterializationTarget(
            asset_kind=AssetKind.DATATABLE,
            modes=frozenset({"commit_existing"}),
            default_mode="commit_existing",
            label="DataTable",
            description="Commit spreadsheet edits back to the bound DataTable transaction stream.",
        ),
    ),
    materializer_factory=_materializer_factory,
    state_schema=SpreadsheetWorkspaceState,
    project_resolver=make_project_resolver(
        _load_model,
        "Spreadsheet workspace not found",
        AssetKind.SPREADSHEET_WORKSPACE.value,
        "asset.read.metadata",
    ),
    publish_adapter_factory=_publish_adapter,
    embed_content_extractor=_embed_content,
    snapshot_recorder=_snapshot_recorder,
    query_tool_factory=_query_tool,
    control_tool_factories=(_control_tool,),
    hub_page_key="spreadsheet",
    badge_color="emerald",
)
