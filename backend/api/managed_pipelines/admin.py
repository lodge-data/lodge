"""Admin managed-pipeline endpoint facade."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.managed_pipelines.backfills import (
    create_definition_backfill,
    get_backfill,
    list_definition_backfills,
)
from backend.api.managed_pipelines.backfills import router as backfill_router
from backend.api.managed_pipelines.branch_catalog import router as branch_catalog_router
from backend.api.managed_pipelines.contracts import (
    _RUN_STREAM_HEARTBEAT_INTERVAL_SECONDS,
    _RUN_STREAM_MAX_DURATION_SECONDS,
    _RUN_STREAM_POLL_INTERVAL_SECONDS,
    _RUN_TERMINAL_STATUSES,
    _WORKER_ONLY_FINGERPRINT_KEYS,
    ConnectorDownstreamTransformRequest,
    DownstreamSweepStatusRead,
    ManagedPipelineBackfillCreateRequest,
    ManagedPipelineGraphResponse,
    ManagedPipelineNodeTypeResponse,
    ManagedPipelineRunPreviewRequest,
    ManagedPipelineRunPreviewResponse,
    ManagedPipelineRunStartRequest,
    PipelineNodeConnectorBindRequest,
    PipelineNodeConnectorCreateRequest,
    PipelineNodeConnectorResponse,
    PipelineNodeTransformBindRequest,
    PipelineNodeTransformCreateRequest,
    PipelineNodeTransformResponse,
)
from backend.api.managed_pipelines.definitions import (
    add_connector_downstream_transform,
    create_definition,
    delete_definition,
    get_definition,
    get_definition_graph,
    list_definition_versions,
    list_definitions,
    list_node_types,
    patch_definition,
    pause_definition,
    preview_definition_run,
)
from backend.api.managed_pipelines.definitions import router as definition_router
from backend.api.managed_pipelines.external_triggers import admin_router as external_trigger_router
from backend.api.managed_pipelines.helpers import (
    _backfill_read,
    _backfill_status_from_run,
    _backfill_window_compare_value,
    _definition_node_specs_with_config,
    _definition_read,
    _definition_trigger_specs,
    _graph_read,
    _load_definition_project,
    _preview_read,
    _run_read,
    _sweep_to_read,
    _sync_backfills_for_run,
    _to_http_error,
)
from backend.api.managed_pipelines.nodes import (
    _bind_transform_node,
    bind_connector_to_node,
    bind_transform_to_node,
    create_connector_for_node,
    create_transform_for_node,
)
from backend.api.managed_pipelines.nodes import router as node_router
from backend.api.managed_pipelines.project_branch_commit import (
    router as project_branch_commit_router,
)
from backend.api.managed_pipelines.project_branch_merge import router as project_branch_merge_router
from backend.api.managed_pipelines.project_branch_staging import (
    router as project_branch_staging_router,
)
from backend.api.managed_pipelines.project_branches import router as project_branch_router
from backend.api.managed_pipelines.run_live_controls import (
    _clear_pipeline_run_cancel_flag,
    _run_snapshot_payload,
    cancel_pipeline_run,
    stream_pipeline_run,
)
from backend.api.managed_pipelines.runs import (
    advance_run,
    get_downstream_freshness,
    get_run,
    list_pipeline_run_events,
    list_runs,
    start_run,
)
from backend.api.managed_pipelines.runs import router as run_router
from backend.api.managed_pipelines.transform_helpers import (
    _copy_transform_for_pipeline_node,
    _copyable_transform_inputs,
    _ensure_transform_can_be_copied,
    _fallback_transform_input_slot,
    _localize_foreign_transform_node_specs,
    _portable_transform_input_slot,
    _unique_transform_display_name,
)
from backend.api.managed_pipelines.trigger_runs import router as trigger_run_router
from backend.api.managed_pipelines.writebacks import router as writeback_router

router = APIRouter()
for route in (
    run_router,
    trigger_run_router,
    definition_router,
    node_router,
    backfill_router,
    writeback_router,
    external_trigger_router,
    branch_catalog_router,
    project_branch_router,
    project_branch_commit_router,
    project_branch_merge_router,
    project_branch_staging_router,
):
    router.include_router(route, prefix="/admin/pipelines", tags=["admin", "pipelines"])

__all__ = [
    "ConnectorDownstreamTransformRequest",
    "DownstreamSweepStatusRead",
    "ManagedPipelineBackfillCreateRequest",
    "ManagedPipelineGraphResponse",
    "ManagedPipelineNodeTypeResponse",
    "ManagedPipelineRunPreviewRequest",
    "ManagedPipelineRunPreviewResponse",
    "ManagedPipelineRunStartRequest",
    "PipelineNodeConnectorBindRequest",
    "PipelineNodeConnectorCreateRequest",
    "PipelineNodeConnectorResponse",
    "PipelineNodeTransformBindRequest",
    "PipelineNodeTransformCreateRequest",
    "PipelineNodeTransformResponse",
    "_RUN_STREAM_HEARTBEAT_INTERVAL_SECONDS",
    "_RUN_STREAM_MAX_DURATION_SECONDS",
    "_RUN_STREAM_POLL_INTERVAL_SECONDS",
    "_RUN_TERMINAL_STATUSES",
    "_WORKER_ONLY_FINGERPRINT_KEYS",
    "_backfill_read",
    "_backfill_status_from_run",
    "_backfill_window_compare_value",
    "_bind_transform_node",
    "_clear_pipeline_run_cancel_flag",
    "_copy_transform_for_pipeline_node",
    "_copyable_transform_inputs",
    "_definition_node_specs_with_config",
    "_definition_read",
    "_definition_trigger_specs",
    "_ensure_transform_can_be_copied",
    "_fallback_transform_input_slot",
    "_graph_read",
    "_load_definition_project",
    "_localize_foreign_transform_node_specs",
    "_portable_transform_input_slot",
    "_preview_read",
    "_run_read",
    "_run_snapshot_payload",
    "_sweep_to_read",
    "_sync_backfills_for_run",
    "_to_http_error",
    "_unique_transform_display_name",
    "add_connector_downstream_transform",
    "advance_run",
    "bind_connector_to_node",
    "bind_transform_to_node",
    "cancel_pipeline_run",
    "create_connector_for_node",
    "create_definition",
    "create_definition_backfill",
    "create_transform_for_node",
    "delete_definition",
    "get_backfill",
    "get_definition",
    "get_definition_graph",
    "get_downstream_freshness",
    "get_run",
    "list_definition_backfills",
    "list_definition_versions",
    "list_definitions",
    "list_node_types",
    "list_pipeline_run_events",
    "list_runs",
    "patch_definition",
    "pause_definition",
    "preview_definition_run",
    "router",
    "start_run",
    "stream_pipeline_run",
]
