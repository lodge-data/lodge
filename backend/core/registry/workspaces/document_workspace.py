"""Document workspace module."""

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
from backend.core.registry.state_schemas import DocumentWorkspaceState
from backend.modules.assets.types import AssetKind


def _load_model() -> type:
    from backend.models.documents.workspaces import DocumentWorkspace

    return DocumentWorkspace


def _publish_adapter():
    from backend.core.publishing.document_workspace import (
        DocumentWorkspacePublishAdapter,
    )

    return DocumentWorkspacePublishAdapter()


def _embed_content(payload: dict[str, Any]) -> dict[str, Any]:
    # ``materialized_text`` is the indexer cache after the cutover;
    # ``legacy_blocknote_json`` is preserved kill-switch data and not
    # surfaced for embedding (it's BlockNote-shaped JSON, not natural
    # language). Pre-cutover payloads carried the JSON under the old
    # ``materialized_json`` key — readers that need it can fall back
    # to that key themselves.
    return {
        "name": payload.get("name"),
        "description": payload.get("description"),
        "content_format": payload.get("content_format"),
        "materialized_text": payload.get("materialized_text"),
    }


def _snapshot_recorder(
    session: Session,
    source_id: uuid.UUID,
    actor_id: uuid.UUID | None,
):
    from backend.modules.versions import snapshot_document_workspace

    return snapshot_document_workspace(
        session,
        source_id,
        label=PUBLISH_CHECKPOINT_LABEL,
        actor_id=actor_id,
    )


def _control_tool(ctx: ToolContext):
    # Document workspace control needs an authenticated user — its
    # operations check user-level permissions on top of project access.
    if ctx.auth_user is None:
        return None
    from backend.core.agent.document_workspace.tool import DocumentWorkspaceControlTool

    return DocumentWorkspaceControlTool(
        ctx.session_factory,
        ctx.project_id,
        ctx.user_id,
        ctx.auth_user,
        fallback_workspace_id=ctx.fallback_workspace_id_for("document_workspace"),
    )


def _materializer_factory():
    from backend.core.workspace_materialization.document_workspace import (
        materializer_factory,
    )

    return materializer_factory()


DOCUMENT_WORKSPACE_MODULE = WorkspaceModule(
    kind=AssetKind.DOCUMENT_WORKSPACE,
    table_name="document_workspaces",
    display_name="Document Workspace",
    display_plural="Document Workspaces",
    icon="document-text",
    is_project_scoped=True,
    route_template="/projects/{project_id}/document-workspaces/{asset_id}",
    model_loader=_load_model,
    name_column="name",
    source_column="source_document_id",
    creatable=True,
    workspace_kind="document_workspace",
    workspace_type="document_workspace",
    capability=get_capability_by_type("document_workspace"),
    consumed_asset_kinds=frozenset({AssetKind.DOCUMENT}),
    produced_asset_kinds=frozenset({AssetKind.DOCUMENT}),
    mutating=True,
    materialization_targets=(
        WorkspaceMaterializationTarget(
            asset_kind=AssetKind.DOCUMENT,
            modes=frozenset({"create_asset"}),
            default_mode="create_asset",
            label="Document",
            description="Materialize the workspace snapshot as a first-class document asset.",
        ),
    ),
    materializer_factory=_materializer_factory,
    state_schema=DocumentWorkspaceState,
    project_resolver=make_project_resolver(
        _load_model,
        "Document workspace not found",
        AssetKind.DOCUMENT_WORKSPACE.value,
        "asset.read.metadata",
    ),
    publish_adapter_factory=_publish_adapter,
    embed_content_extractor=_embed_content,
    snapshot_recorder=_snapshot_recorder,
    control_tool_factories=(_control_tool,),
    hub_page_key="document_workspace",
    badge_color="cyan",
)
