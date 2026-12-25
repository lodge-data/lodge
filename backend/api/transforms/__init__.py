"""Transforms HTTP API facade."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.transforms.contracts import (
    DebugTransformResponse,
    DependencyGraphEdgeOut,
    DependencyGraphNodeOut,
    DependencyGraphResponse,
    FilterSpecPayload,
    RunTransformResponse,
    SnapshotRequest,
    TransformExecutionLineageResponse,
    TransformExecutionLineageRun,
    TransformExecutionMaterializationRef,
    TransformExecutionVersionRef,
    TransformInputIssue,
    TransformLineageAssetRef,
    TransformOperationSpecRead,
    TransformUsageResponse,
)
from backend.api.transforms.core import (
    create_transform,
    debug_transform,
    debug_transform_endpoint,
    get_transform,
    list_transform_input_issues,
    run_transform,
    update_transform,
)
from backend.api.transforms.core import router as core_router
from backend.api.transforms.graph import get_transform_dependency_graph
from backend.api.transforms.graph import router as graph_router
from backend.api.transforms.helpers import (
    _DEFAULT_TRANSFORM_NAMES,
    _as_utc,
    _datatable_ref,
    _materialization_for_run,
    _next_default_transform_name,
    _transform_input_refs,
    _transform_output_ref,
    _validate_inputs_or_422,
    _validate_operation_or_422,
    _version_for_run,
)
from backend.api.transforms.operations import list_transform_operation_kinds
from backend.api.transforms.operations import router as operation_router
from backend.api.transforms.projects import (
    create_transform_from_filter_spec,
    list_project_transforms,
)
from backend.api.transforms.projects import router as filter_spec_router
from backend.api.transforms.usage import (
    get_transform_execution_lineage,
    get_transform_usage,
)
from backend.api.transforms.usage import router as usage_router
from backend.api.transforms.versions import (
    count_transform_versions,
    create_transform_version,
    diff_transform_versions,
    list_transform_versions,
    read_transform_version,
    restore_transform_version,
)
from backend.api.transforms.versions import router as versions_router

router = APIRouter()
for route in (
    operation_router,
    core_router,
    versions_router,
    usage_router,
):
    router.include_router(route)


__all__ = [
    "DebugTransformResponse",
    "DependencyGraphEdgeOut",
    "DependencyGraphNodeOut",
    "DependencyGraphResponse",
    "FilterSpecPayload",
    "RunTransformResponse",
    "SnapshotRequest",
    "TransformExecutionLineageResponse",
    "TransformExecutionLineageRun",
    "TransformExecutionMaterializationRef",
    "TransformExecutionVersionRef",
    "TransformInputIssue",
    "TransformLineageAssetRef",
    "TransformOperationSpecRead",
    "TransformUsageResponse",
    "_DEFAULT_TRANSFORM_NAMES",
    "_as_utc",
    "_datatable_ref",
    "_materialization_for_run",
    "_next_default_transform_name",
    "_transform_input_refs",
    "_transform_output_ref",
    "_validate_inputs_or_422",
    "_validate_operation_or_422",
    "_version_for_run",
    "count_transform_versions",
    "create_transform",
    "create_transform_from_filter_spec",
    "create_transform_version",
    "debug_transform",
    "debug_transform_endpoint",
    "diff_transform_versions",
    "filter_spec_router",
    "get_transform",
    "get_transform_dependency_graph",
    "get_transform_execution_lineage",
    "get_transform_usage",
    "graph_router",
    "list_project_transforms",
    "list_transform_input_issues",
    "list_transform_operation_kinds",
    "list_transform_versions",
    "read_transform_version",
    "restore_transform_version",
    "router",
    "run_transform",
    "update_transform",
]
