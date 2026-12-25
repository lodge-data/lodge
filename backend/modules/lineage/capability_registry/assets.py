"""Asset-kind lineage capability declarations."""

from __future__ import annotations

from backend.modules.assets.types import AssetKind
from backend.modules.lineage.capability_contracts import LocatorType, ProvenanceGranularity
from backend.modules.lineage.capability_registry.common import _asset_kind_cap

ASSET_KIND_CAPABILITIES = (
    _asset_kind_cap(
        AssetKind.APP_WORKSPACE,
        label="App Workspace",
        granularities=(ProvenanceGranularity.ASSET,),
        locator_types=(LocatorType.WHOLE_ASSET,),
        tests=("backend/tests/core/agent/test_app_workspace_tools.py",),
    ),
    _asset_kind_cap(
        AssetKind.ENTITY,
        label="Entity",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.PROPERTY,
        ),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.ENTITY_PROPERTY,
            LocatorType.ENTITY_RELATIONSHIP,
        ),
        tests=("backend/tests/unit/ontology/test_entity_lineage_emission.py",),
    ),
    _asset_kind_cap(
        AssetKind.RELATIONSHIP,
        label="Relationship",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.PROPERTY,
        ),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.ENTITY_RELATIONSHIP,
        ),
        tests=("backend/tests/unit/apps/test_asset_locators.py",),
    ),
    _asset_kind_cap(
        AssetKind.CONNECTOR,
        label="Connector",
        granularities=(ProvenanceGranularity.ASSET,),
        locator_types=(LocatorType.WHOLE_ASSET,),
        tests=("backend/tests/unit/pipelines/test_connector_asset_lineage.py",),
    ),
    _asset_kind_cap(
        AssetKind.DATATABLE,
        label="DataTable",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.SUB_ASSET,
            ProvenanceGranularity.PROPERTY,
        ),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.TABLE_ROW,
            LocatorType.TABLE_COLUMN,
            LocatorType.TABLE_CELL,
        ),
        tests=("backend/tests/unit/ontology/test_record_citations.py",),
    ),
    _asset_kind_cap(
        AssetKind.MODEL,
        label="Model",
        granularities=(ProvenanceGranularity.ASSET,),
        locator_types=(LocatorType.WHOLE_ASSET,),
        tests=("backend/tests/unit/modeling/test_modeling_lineage.py",),
    ),
    _asset_kind_cap(
        AssetKind.MODEL_STUDIO,
        label="Model Workspace",
        granularities=(ProvenanceGranularity.ASSET,),
        locator_types=(LocatorType.WHOLE_ASSET,),
        tests=("backend/tests/api/modeling/test_model_workspace_open.py",),
    ),
    _asset_kind_cap(
        AssetKind.ONTOLOGY_STUDIO,
        label="Ontology Studio",
        granularities=(ProvenanceGranularity.ASSET,),
        locator_types=(LocatorType.WHOLE_ASSET,),
        tests=("backend/tests/api/ontology/test_ontology_studio_reader_compatibility.py",),
    ),
    _asset_kind_cap(
        AssetKind.DOCUMENT,
        label="Document",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.SUB_ASSET),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.DOCUMENT_POSITION,
            LocatorType.SOURCE_VERSION,
        ),
    ),
    _asset_kind_cap(
        AssetKind.FILE,
        label="File",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.SUB_ASSET),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.FILE_POSITION,
            LocatorType.SOURCE_VERSION,
        ),
    ),
    _asset_kind_cap(
        AssetKind.VIDEO,
        label="Video",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.SUB_ASSET),
        locator_types=(LocatorType.WHOLE_ASSET, LocatorType.VIDEO_TIME_RANGE),
        tests=("backend/tests/api/misc/test_video_promotion.py",),
    ),
    _asset_kind_cap(
        AssetKind.VIDEO_WORKSPACE,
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
        tests=("backend/tests/api/misc/test_video_promotion.py",),
    ),
    _asset_kind_cap(
        AssetKind.TABULAR_ONTOLOGY_MAPPING,
        label="Tabular Ontology Mapping",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.PROPERTY),
        locator_types=(LocatorType.WHOLE_ASSET, LocatorType.ENTITY_PROPERTY),
        tests=("backend/tests/integration/tabular/test_tabular_ontology_materialization_part01.py",),
    ),
    _asset_kind_cap(
        AssetKind.NETWORK_GRAPH_PROJECTION,
        label="Network Graph Projection",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.SUB_ASSET),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.NETWORK_NODE,
            LocatorType.NETWORK_EDGE,
            LocatorType.ENTITY_RELATIONSHIP,
        ),
        tests=("backend/tests/unit/network/test_network_graph_projection_materialization.py",),
    ),
    _asset_kind_cap(
        AssetKind.DOCUMENT_WORKSPACE,
        label="Document Workspace",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.SUB_ASSET),
        locator_types=(LocatorType.WHOLE_ASSET, LocatorType.DOCUMENT_POSITION),
        tests=("backend/tests/unit/publishing/test_document_workspace_adapter.py",),
    ),
    _asset_kind_cap(
        AssetKind.NETWORK_MAPPING,
        label="Network Mapping",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.SUB_ASSET),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.NETWORK_NODE,
            LocatorType.NETWORK_EDGE,
            LocatorType.ENTITY_RELATIONSHIP,
        ),
    ),
    _asset_kind_cap(
        AssetKind.NETWORK_WORKSPACE,
        label="Network Workspace",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.SUB_ASSET),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.NETWORK_NODE,
            LocatorType.NETWORK_EDGE,
            LocatorType.ENTITY_PROPERTY,
        ),
        tests=("backend/tests/unit/publishing/test_network_adapter.py",),
    ),
    _asset_kind_cap(
        AssetKind.SPREADSHEET_WORKSPACE,
        label="Spreadsheet Workspace",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.SUB_ASSET,
            ProvenanceGranularity.PROPERTY,
        ),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.SPREADSHEET_RANGE,
            LocatorType.TABLE_CELL,
        ),
        tests=("backend/tests/unit/publishing/test_spreadsheet_adapter.py",),
    ),
    _asset_kind_cap(
        AssetKind.ONTOLOGY_WORKSPACE,
        label="Ontology Workspace",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.SUB_ASSET,
            ProvenanceGranularity.ACTION,
        ),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.ONTOLOGY_DEFINITION,
            LocatorType.OPERATIONS_DEFINITION,
            LocatorType.ACTION_COMMAND,
        ),
        tests=(
            "backend/tests/unit/ontology/test_ontology_workspace_asset_locators.py",
            "backend/tests/core/agent/test_ontology_workspace_tools.py",
        ),
    ),
    _asset_kind_cap(
        AssetKind.PUBLISHED_DATASET,
        label="Published Dataset",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.SUB_ASSET),
        locator_types=(LocatorType.WHOLE_ASSET, LocatorType.PUBLISHED_FRAGMENT),
        tests=("backend/tests/unit/publishing/test_publication_edges.py",),
    ),
    _asset_kind_cap(
        AssetKind.TRANSFORM,
        label="Transform",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.SUB_ASSET,
            ProvenanceGranularity.ACTION,
        ),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.TRANSFORM_STEP,
            LocatorType.TABLE_COLUMN,
        ),
        tests=("backend/tests/api/pipelines/test_transform_execution_lineage.py",),
    ),
    _asset_kind_cap(
        AssetKind.WORKFLOW_AUTOMATION,
        label="Pipeline",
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
        tests=(
            "backend/tests/unit/pipelines/test_managed_pipeline_run_finalization.py",
            "backend/tests/core/agent/test_workflow_automation_generation_controls.py",
        ),
    ),
    _asset_kind_cap(
        AssetKind.CONVERSATION,
        label="Conversation",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.ACTION),
        locator_types=(LocatorType.WHOLE_ASSET, LocatorType.ACTION_COMMAND),
        tests=("backend/tests/contracts/registry/test_workspace_module_contract.py",),
    ),
    _asset_kind_cap(
        AssetKind.ONTOLOGY_OPERATION,
        label="Ontology Operation",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.ACTION),
        locator_types=(LocatorType.WHOLE_ASSET, LocatorType.ACTION_COMMAND),
        # Repointed when the pipeline operation nodes were deleted. Operation
        # lineage is now exercised where operations actually run: through the
        # rules that fire them and the adapters that back them.
        tests=(
            "backend/tests/unit/operations/test_operational_rules_core.py",
            "backend/tests/unit/agent/test_operation_agent_task_adapter.py",
        ),
    ),
    _asset_kind_cap(
        AssetKind.WEB_CORPUS,
        label="Web Corpus",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.SUB_ASSET),
        locator_types=(LocatorType.WHOLE_ASSET, LocatorType.SOURCE_VERSION),
        tests=("backend/tests/unit/ontology/test_web_corpus_extraction_sync.py",),
    ),
)


__all__ = ["ASSET_KIND_CAPABILITIES"]
