"""Agent-control lineage capability declarations."""

from __future__ import annotations

from backend.modules.assets.types import AssetKind
from backend.modules.lineage.capability_contracts import LocatorType
from backend.modules.lineage.capability_registry.common import _control_cap

AGENT_CONTROL_CAPABILITIES = (
    _control_cap(
        "control_app_workspace",
        label="App Workspace Control",
        locator_types=(LocatorType.WHOLE_ASSET,),
        related_asset_kinds=(AssetKind.APP_WORKSPACE,),
        emits_provenance_envelope=True,
        tests=("backend/tests/core/agent/test_app_workspace_tools.py",),
    ),
    _control_cap(
        "agent_provenance",
        label="Agent Provenance Helper",
        locator_types=(LocatorType.WHOLE_ASSET,),
        related_asset_kinds=(AssetKind.CONVERSATION,),
        emits_provenance_envelope=True,
        tests=("backend/tests/contracts/lineage/test_lineage_emitter_manifest_contract.py",),
    ),
    _control_cap(
        "control_network_workspace",
        label="Network Workspace Control",
        locator_types=(LocatorType.NETWORK_NODE, LocatorType.NETWORK_EDGE),
        related_asset_kinds=(AssetKind.NETWORK_WORKSPACE, AssetKind.ENTITY),
        emits_provenance_envelope=False,
    ),
    _control_cap(
        "update_network_workspace",
        label="Managed Pipeline Network Workspace Update",
        locator_types=(LocatorType.NETWORK_NODE,),
        related_asset_kinds=(AssetKind.NETWORK_WORKSPACE, AssetKind.ENTITY),
        emits_provenance_envelope=True,
        tests=("backend/tests/contracts/lineage/test_lineage_emitter_manifest_contract.py",),
    ),
    _control_cap(
        "network_mapping_control",
        label="Network Mapping Control",
        locator_types=(
            LocatorType.NETWORK_NODE,
            LocatorType.NETWORK_EDGE,
            LocatorType.ENTITY_RELATIONSHIP,
        ),
        related_asset_kinds=(AssetKind.NETWORK_MAPPING, AssetKind.ENTITY),
        emits_provenance_envelope=True,
    ),
    _control_cap(
        "control_document_workspace",
        label="Document Workspace Control",
        locator_types=(LocatorType.DOCUMENT_POSITION,),
        related_asset_kinds=(AssetKind.DOCUMENT_WORKSPACE, AssetKind.DOCUMENT),
        emits_provenance_envelope=True,
        tests=("backend/tests/workers/test_document_workspace_reextract.py",),
    ),
    _control_cap(
        "control_video_workspace",
        label="Video Workspace Control",
        locator_types=(LocatorType.VIDEO_TIME_RANGE,),
        related_asset_kinds=(AssetKind.VIDEO_WORKSPACE, AssetKind.VIDEO),
        emits_provenance_envelope=True,
        tests=("backend/tests/api/misc/test_video_promotion.py",),
    ),
    _control_cap(
        "control_transform_workspace",
        label="Transform Workspace Control",
        locator_types=(
            LocatorType.TRANSFORM_STEP,
            LocatorType.TABLE_ROW,
            LocatorType.TABLE_COLUMN,
        ),
        related_asset_kinds=(AssetKind.TRANSFORM, AssetKind.DATATABLE),
        emits_provenance_envelope=True,
        tests=("backend/tests/api/pipelines/test_transform_execution_lineage.py",),
    ),
    _control_cap(
        "control_spreadsheet_workspace",
        label="Spreadsheet Workspace Control",
        locator_types=(LocatorType.SPREADSHEET_RANGE, LocatorType.TABLE_CELL),
        related_asset_kinds=(AssetKind.SPREADSHEET_WORKSPACE, AssetKind.DATATABLE),
        emits_provenance_envelope=True,
        tests=("backend/tests/core/agent/test_spreadsheet_tools.py",),
    ),
    _control_cap(
        "run_python",
        label="Agent Sandbox + Artifact Delivery",
        # deliver_file materializes a File asset and links it to the
        # conversation plus every consulted/cited session source with
        # chunk-level locators (record_artifact_source_edges).
        locator_types=(LocatorType.WHOLE_ASSET, LocatorType.DOCUMENT_POSITION),
        related_asset_kinds=(
            AssetKind.FILE,
            AssetKind.DOCUMENT,
            AssetKind.DATATABLE,
            AssetKind.CONVERSATION,
        ),
        emits_provenance_envelope=True,
        tests=(
            "backend/tests/core/agent/test_run_python_tool.py",
            "backend/tests/core/agent/test_artifact_source_edges.py",
        ),
    ),
    _control_cap(
        "materialize_artifact",
        label="Agent Artifact Materialization",
        locator_types=(LocatorType.WHOLE_ASSET,),
        related_asset_kinds=(AssetKind.FILE, AssetKind.CONVERSATION),
        emits_provenance_envelope=True,
        tests=("backend/tests/core/agent/test_artifact_source_edges.py",),
    ),
    _control_cap(
        "load_records",
        label="File and Table Record Loads",
        locator_types=(LocatorType.ONTOLOGY_DEFINITION,),
        related_asset_kinds=(
            AssetKind.ONTOLOGY_STUDIO,
            AssetKind.FILE,
            AssetKind.DATATABLE,
        ),
        emits_provenance_envelope=True,
        tests=("backend/tests/core/agent/test_load_records.py",),
    ),
    _control_cap(
        "control_ontology_workspace",
        label="Ontology Workspace Control",
        # OPERATIONS_DEFINITION came across with the retired Operations
        # control tool: this tool now authors action types and rules, and
        # stamps their locators.
        #
        # create_geofence and archive_geofence are ENTITY writes, not
        # definition writes, and that is the explicit stance rather than an
        # oversight: a geofence is an ordinary operational entity (see
        # modules/ontology/geo/geofences), so its provenance anchors on the
        # workspace and names the entity, exactly as the other entity-touching
        # actions on this tool do. AssetKind.ENTITY below is what covers them;
        # they need no locator type of their own because a fence is a whole
        # object, never a position inside one. list_geofences is a read and
        # emits nothing.
        locator_types=(LocatorType.ONTOLOGY_DEFINITION, LocatorType.OPERATIONS_DEFINITION),
        related_asset_kinds=(
            AssetKind.ONTOLOGY_STUDIO,
            AssetKind.ONTOLOGY_WORKSPACE,
            AssetKind.ENTITY,
        ),
        emits_provenance_envelope=True,
        tests=(
            "backend/tests/core/agent/test_ontology_workspace_tools.py",
            "backend/tests/unit/network/test_geofence_agent_actions.py",
        ),
    ),
    _control_cap(
        "control_workflow_automation",
        label="Pipeline Control",
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.WORKFLOW_NODE,
            LocatorType.WORKFLOW_RUN_OUTPUT,
        ),
        related_asset_kinds=(
            AssetKind.WORKFLOW_AUTOMATION,
            AssetKind.CONNECTOR,
            AssetKind.DATATABLE,
            AssetKind.DOCUMENT,
        ),
        emits_provenance_envelope=True,
        tests=("backend/tests/core/agent/test_workflow_automation_generation_controls.py",),
    ),
    _control_cap(
        "infer_model",
        label="Governed Model Inference",
        locator_types=(LocatorType.WHOLE_ASSET,),
        related_asset_kinds=(AssetKind.MODEL,),
        emits_provenance_envelope=True,
        tests=("backend/tests/unit/modeling/test_model_inference_tool.py",),
    ),
)


__all__ = ["AGENT_CONTROL_CAPABILITIES"]
