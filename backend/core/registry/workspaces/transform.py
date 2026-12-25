"""Transform workspace module."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.agent.workspace_capabilities import get_capability_by_type
from backend.core.registry.modules import (
    PUBLISH_CHECKPOINT_LABEL,
    ToolContext,
    WorkspaceModule,
    make_project_resolver,
)
from backend.core.registry.state_schemas import TransformState
from backend.modules.assets.types import AssetKind


def _load_model() -> type:
    from backend.models.transforms import Transform

    return Transform


def _publish_adapter():
    from backend.core.publishing.transform import TransformPublishAdapter

    return TransformPublishAdapter()


def _embed_content(payload: dict[str, Any]) -> dict[str, Any]:
    output = payload.get("output")
    run = payload.get("run")
    version_pin = payload.get("version_pin")
    return {
        "source_type": "transform",
        "display_name": payload.get("display_name"),
        "description": payload.get("description"),
        "kind": payload.get("kind"),
        "source_code": payload.get("source_code"),
        "inputs": payload.get("inputs", []),
        "output": {
            "asset_kind": output.get("asset_kind"),
        }
        if isinstance(output, dict)
        else None,
        "schedule_cron": payload.get("schedule_cron"),
        "auto_rerun_on_upstream": bool(payload.get("auto_rerun_on_upstream")),
        "tests": [
            {
                "name": test.get("name"),
                "description": test.get("description"),
                "fixture_inputs": test.get("fixture_inputs", []),
                "expected_row_count": test.get("expected_row_count"),
                "last_outcome": test.get("last_outcome"),
            }
            for test in payload.get("tests", [])
            if isinstance(test, dict)
        ],
        "run": {"last_run_at": run.get("last_run_at")} if isinstance(run, dict) else None,
        "version": payload.get("version"),
        "version_pin": {
            "version_number": version_pin.get("version_number"),
            "captured_at": version_pin.get("captured_at"),
            "label": version_pin.get("label"),
        }
        if isinstance(version_pin, dict)
        else None,
    }


def _snapshot_recorder(
    session: Session,
    source_id: uuid.UUID,
    actor_id: uuid.UUID | None,
):
    from backend.modules.versions import snapshot_transform

    return snapshot_transform(
        session,
        source_id,
        label=PUBLISH_CHECKPOINT_LABEL,
        actor_id=actor_id,
    )


def _query_tool(ctx: ToolContext):
    from backend.core.agent.transform import QueryTransformWorkspaceTool

    return QueryTransformWorkspaceTool(
        ctx.session_factory,
        ctx.project_id,
        fallback_workspace_id=ctx.fallback_workspace_id_for("transform"),
        user=ctx.auth_user,
        user_id=ctx.user_id,
    )


def _control_tool(ctx: ToolContext):
    # Transform control needs an authenticated user (run permissions).
    if ctx.auth_user is None:
        return None
    from backend.core.agent.transform import TransformControlTool

    return TransformControlTool(
        ctx.session_factory,
        ctx.project_id,
        ctx.user_id,
        ctx.auth_user,
        fallback_workspace_id=ctx.fallback_workspace_id_for("transform"),
    )


TRANSFORM_MODULE = WorkspaceModule(
    kind=AssetKind.TRANSFORM,
    table_name="transforms",
    display_name="Transform",
    display_plural="Transforms",
    icon="bolt",
    is_project_scoped=True,
    route_template="/projects/{project_id}/transforms/{asset_id}",
    model_loader=_load_model,
    name_column="display_name",
    owner_column="created_by",
    creatable=True,
    workspace_kind="transform",
    workspace_type="transform",
    capability=get_capability_by_type("transform"),
    consumed_asset_kinds=frozenset({AssetKind.DATATABLE}),
    produced_asset_kinds=frozenset({AssetKind.DATATABLE}),
    state_schema=TransformState,
    project_resolver=make_project_resolver(
        _load_model,
        "Transform not found",
        AssetKind.TRANSFORM.value,
        "asset.read.metadata",
    ),
    publish_adapter_factory=_publish_adapter,
    embed_content_extractor=_embed_content,
    snapshot_recorder=_snapshot_recorder,
    query_tool_factory=_query_tool,
    control_tool_factories=(_control_tool,),
    hub_page_key="transform",
    badge_color="yellow",
)
