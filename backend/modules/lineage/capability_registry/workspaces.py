"""Workspace-module lineage capability declarations."""

from __future__ import annotations

from backend.modules.assets.types import AssetKind
from backend.modules.lineage.capability_contracts import LocatorType, ProvenanceGranularity
from backend.modules.lineage.capability_registry.common import _workspace_cap

WORKSPACE_CAPABILITIES = (
    _workspace_cap(
        workspace_type="app",
        label="App Workspace",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.ACTION,
        ),
        locator_types=(LocatorType.WHOLE_ASSET, LocatorType.ACTION_COMMAND),
        related_asset_kinds=(AssetKind.APP_WORKSPACE, AssetKind.ENTITY),
        tests=("backend/tests/core/agent/test_app_workspace_tools.py",),
    ),
    _workspace_cap(
        workspace_type="document_workspace",
        label="Document Workspace",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.SUB_ASSET,
            ProvenanceGranularity.ACTION,
        ),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.DOCUMENT_POSITION,
            LocatorType.ACTION_COMMAND,
        ),
        related_asset_kinds=(AssetKind.DOCUMENT_WORKSPACE, AssetKind.DOCUMENT),
        tests=("backend/tests/unit/publishing/test_document_workspace_adapter.py",),
    ),
    _workspace_cap(
        workspace_type="video",
        label="Video Workspace",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.SUB_ASSET,
            ProvenanceGranularity.ACTION,
        ),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.VIDEO_TIME_RANGE,
            LocatorType.ACTION_COMMAND,
        ),
        related_asset_kinds=(AssetKind.VIDEO_WORKSPACE, AssetKind.VIDEO),
        tests=("backend/tests/api/misc/test_video_promotion.py",),
    ),
    _workspace_cap(
        workspace_type="network",
        label="Network Workspace",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.SUB_ASSET,
            ProvenanceGranularity.PROPERTY,
            ProvenanceGranularity.ACTION,
        ),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.NETWORK_NODE,
            LocatorType.NETWORK_EDGE,
            LocatorType.ENTITY_PROPERTY,
            LocatorType.ACTION_COMMAND,
        ),
        related_asset_kinds=(
            AssetKind.NETWORK_WORKSPACE,
            AssetKind.NETWORK_MAPPING,
            AssetKind.ENTITY,
        ),
        tests=("backend/tests/unit/publishing/test_network_adapter.py",),
    ),
    _workspace_cap(
        workspace_type="spreadsheet",
        label="Spreadsheet Workspace",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.SUB_ASSET,
            ProvenanceGranularity.PROPERTY,
            ProvenanceGranularity.ACTION,
        ),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.SPREADSHEET_RANGE,
            LocatorType.TABLE_CELL,
            LocatorType.ACTION_COMMAND,
        ),
        related_asset_kinds=(AssetKind.SPREADSHEET_WORKSPACE, AssetKind.DATATABLE),
        tests=("backend/tests/unit/publishing/test_spreadsheet_adapter.py",),
    ),
    _workspace_cap(
        workspace_type="ontology",
        label="Ontology Workspace",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.SUB_ASSET,
            ProvenanceGranularity.ACTION,
        ),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.ONTOLOGY_DEFINITION,
            LocatorType.ACTION_COMMAND,
        ),
        related_asset_kinds=(
            AssetKind.ONTOLOGY_STUDIO,
            AssetKind.ENTITY,
            AssetKind.DOCUMENT,
        ),
        tests=("backend/tests/core/agent/test_ontology_workspace_tools.py",),
    ),
    _workspace_cap(
        workspace_type="transform",
        label="Transform Workspace",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.SUB_ASSET,
            ProvenanceGranularity.ACTION,
        ),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.TRANSFORM_STEP,
            LocatorType.TABLE_ROW,
            LocatorType.TABLE_COLUMN,
            LocatorType.ACTION_COMMAND,
        ),
        related_asset_kinds=(AssetKind.TRANSFORM, AssetKind.DATATABLE),
        tests=("backend/tests/api/pipelines/test_transform_execution_lineage.py",),
    ),
    _workspace_cap(
        workspace_type="publication",
        label="Publication Workspace",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.SUB_ASSET),
        locator_types=(LocatorType.WHOLE_ASSET, LocatorType.PUBLISHED_FRAGMENT),
        related_asset_kinds=(AssetKind.PUBLISHED_DATASET,),
        tests=("backend/tests/unit/publishing/test_publication_edges.py",),
    ),
    _workspace_cap(
        workspace_type="workflow_automation",
        label="Pipeline Workspace",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.ACTION,
        ),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.WORKFLOW_NODE,
            LocatorType.WORKFLOW_RUN_OUTPUT,
            LocatorType.ACTION_COMMAND,
        ),
        related_asset_kinds=(
            AssetKind.WORKFLOW_AUTOMATION,
            AssetKind.CONNECTOR,
            AssetKind.DATATABLE,
            AssetKind.DOCUMENT,
        ),
        tests=(
            "backend/tests/unit/pipelines/test_managed_pipeline_run_finalization.py",
            "backend/tests/core/agent/test_workflow_automation_generation_controls.py",
        ),
    ),
    _workspace_cap(
        workspace_type="model_studio",
        label="Model Workspace",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.ACTION,
        ),
        locator_types=(LocatorType.WHOLE_ASSET, LocatorType.ACTION_COMMAND),
        related_asset_kinds=(
            AssetKind.MODEL_STUDIO,
            AssetKind.MODEL,
            AssetKind.DATATABLE,
        ),
        tests=(
            "backend/tests/api/modeling/test_model_workspace_open.py",
            "backend/tests/unit/modeling/test_modeling_lineage.py",
        ),
    ),
)


__all__ = ["WORKSPACE_CAPABILITIES"]
