"""Processing-job lineage capability declarations."""

from __future__ import annotations

from backend.modules.assets.types import AssetKind
from backend.modules.lineage.capability_contracts import (
    LineageSurfaceKind,
    LocatorType,
    ProvenanceGranularity,
)
from backend.modules.lineage.capability_registry.common import _cap, _processing_cap

ASSET_GRAPH_PROCESSING_SURFACE_IDS: frozenset[str] = frozenset(
    {
        "datatable",
        "document.chunks",
        "document.vectors",
        "entities",
        "entity_brief_refresh",
        "entity_source_facts",
        "network_mapping",
        "network_graph_binary_artifact",
        "network_graph_projection",
        "network_graph_projection_all",
        "network_graph_projection_operational",
        "schema_snapshot",
        "tabular_ontology",
    }
)
PROCESSING_SURFACE_IDS: frozenset[str] = ASSET_GRAPH_PROCESSING_SURFACE_IDS | frozenset(
    {
        "connector_sync",
        "document_workspace_materialize",
        "manual_citation_write",
        "library_copy",
        "project_branch_merge",
        "spreadsheet_materialize",
        "table_csv_upload",
        "transform_run",
        "workflow_agent_task",
    }
)

PROCESSING_JOB_CAPABILITIES = (
    _processing_cap(
        "library_copy",
        label="Library Copy",
        granularities=(ProvenanceGranularity.ASSET,),
        locator_types=(LocatorType.WHOLE_ASSET,),
        related_asset_kinds=tuple(
            kind
            for kind in AssetKind
            if kind
            not in {
                AssetKind.ENTITY,
                AssetKind.RELATIONSHIP,
                AssetKind.ONTOLOGY_OPERATION,
                AssetKind.MODEL_STUDIO,
                AssetKind.ONTOLOGY_STUDIO,
                AssetKind.ONTOLOGY_WORKSPACE,
                AssetKind.NETWORK_GRAPH_PROJECTION,
            }
        ),
        tests=("backend/tests/integration/apps/test_library_copy_content.py",),
    ),
    _cap(
        surface_kind=LineageSurfaceKind.PROCESSING_JOB,
        surface_id="entity_brief_refresh",
        label="Entity Card Context Refresh",
        granularities=(ProvenanceGranularity.ASSET,),
        locator_types=(LocatorType.WHOLE_ASSET,),
        related_asset_kinds=(AssetKind.ENTITY,),
        envelope_fields=(),
        emits_provenance_envelope=False,
        traceability_guarantees=(
            "Each committed cache batch audits its complete entity IDs and read timestamp.",
            "Entity and relationship provenance remains on the canonical source assets.",
        ),
        unsupported_cases=("Derived card caches do not mutate or rematerialize source assets.",),
        test_markers=("backend/tests/api/ontology/test_prepared_entity_briefs.py",),
    ),
    _processing_cap(
        "document.chunks",
        label="Document Chunking",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.SUB_ASSET),
        locator_types=(LocatorType.WHOLE_ASSET, LocatorType.DOCUMENT_POSITION),
        related_asset_kinds=(AssetKind.DOCUMENT,),
        tests=("backend/tests/unit/network/test_asset_graph_dispatch.py",),
    ),
    _processing_cap(
        "document.vectors",
        label="Document Vectorization",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.SUB_ASSET),
        locator_types=(LocatorType.WHOLE_ASSET, LocatorType.DOCUMENT_POSITION),
        related_asset_kinds=(AssetKind.DOCUMENT,),
        tests=("backend/tests/unit/network/test_asset_graph_dispatch.py",),
    ),
    _processing_cap(
        "entities",
        label="Entity Extraction",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.PROPERTY,
        ),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.DOCUMENT_POSITION,
            LocatorType.ENTITY_PROPERTY,
            LocatorType.ENTITY_RELATIONSHIP,
        ),
        related_asset_kinds=(AssetKind.DOCUMENT, AssetKind.ENTITY),
        tests=("backend/tests/unit/ontology/test_entity_lineage_emission.py",),
    ),
    _processing_cap(
        "entity_source_facts",
        label="Resolved Entity Source Fact Extraction",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.SUB_ASSET,
            ProvenanceGranularity.PROPERTY,
        ),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.DOCUMENT_POSITION,
            LocatorType.TABLE_ROW,
            LocatorType.TABLE_COLUMN,
            LocatorType.TABLE_CELL,
            LocatorType.ENTITY_PROPERTY,
        ),
        related_asset_kinds=(AssetKind.DOCUMENT, AssetKind.DATATABLE, AssetKind.ENTITY),
        tests=(
            "backend/tests/unit/ontology/test_entity_source_links.py",
            "backend/tests/unit/ontology/test_entity_source_extraction.py",
        ),
    ),
    _processing_cap(
        "datatable",
        label="DataTable Materialization",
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
        related_asset_kinds=(AssetKind.DATATABLE,),
        tests=("backend/tests/unit/pipelines/test_transform_lineage.py",),
    ),
    _processing_cap(
        "schema_snapshot",
        label="DataTable Schema Snapshot",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.PROPERTY),
        locator_types=(LocatorType.WHOLE_ASSET, LocatorType.TABLE_COLUMN),
        related_asset_kinds=(AssetKind.DATATABLE,),
        tests=("backend/tests/unit/network/test_asset_graph_dispatch.py",),
    ),
    _processing_cap(
        "network_mapping",
        label="Network Mapping Materialization",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.SUB_ASSET),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.NETWORK_NODE,
            LocatorType.NETWORK_EDGE,
            LocatorType.ENTITY_RELATIONSHIP,
        ),
        related_asset_kinds=(AssetKind.NETWORK_MAPPING, AssetKind.ENTITY),
        tests=("backend/tests/unit/network/test_asset_graph_dispatch.py",),
    ),
    _processing_cap(
        "network_graph_binary_artifact",
        label="Network Graph Binary Artifact",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.SUB_ASSET),
        locator_types=(LocatorType.WHOLE_ASSET, LocatorType.NETWORK_NODE, LocatorType.NETWORK_EDGE),
        related_asset_kinds=(AssetKind.NETWORK_GRAPH_PROJECTION, AssetKind.ENTITY),
        tests=(
            "backend/tests/unit/network/test_network_graph_artifact_requests.py",
            "backend/tests/unit/network/test_network_graph_binary_full_streaming.py",
        ),
    ),
    *(
        _processing_cap(
            surface_id,
            label=label,
            granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.SUB_ASSET),
            locator_types=(
                LocatorType.WHOLE_ASSET,
                LocatorType.NETWORK_NODE,
                LocatorType.NETWORK_EDGE,
                LocatorType.ENTITY_RELATIONSHIP,
            ),
            related_asset_kinds=(AssetKind.NETWORK_GRAPH_PROJECTION, AssetKind.ENTITY),
            tests=("backend/tests/unit/network/test_network_graph_projection_materialization.py",),
        )
        for surface_id, label in (
            ("network_graph_projection", "Network Graph Projection Materialization"),
            ("network_graph_projection_all", "All Layers Network Graph Projection Materialization"),
            (
                "network_graph_projection_operational",
                "Operational Network Graph Projection Materialization",
            ),
        )
    ),
    _processing_cap(
        "tabular_ontology",
        label="Tabular Ontology Materialization",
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
            LocatorType.ENTITY_PROPERTY,
        ),
        related_asset_kinds=(AssetKind.DATATABLE, AssetKind.ENTITY),
        tests=("backend/tests/unit/ontology/test_entity_lineage_emission.py",),
    ),
    _processing_cap(
        "tabular_agent_entities",
        label="Tabular Row-Agent Entity Projection",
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
            LocatorType.ENTITY_PROPERTY,
        ),
        related_asset_kinds=(AssetKind.DATATABLE, AssetKind.ENTITY),
        tests=("backend/tests/unit/ontology/test_entity_lineage_emission.py",),
    ),
    _processing_cap(
        "connector_sync",
        label="Connector Sync",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.SUB_ASSET),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.DOCUMENT_POSITION,
            LocatorType.TABLE_ROW,
            LocatorType.SOURCE_VERSION,
        ),
        related_asset_kinds=(AssetKind.DOCUMENT, AssetKind.DATATABLE),
        tests=("backend/tests/api/pipelines/test_connectors_connector_sync_runs_history.py",),
    ),
    _processing_cap(
        "table_csv_upload",
        label="Table CSV Upload",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.PROPERTY),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.TABLE_ROW,
            LocatorType.TABLE_COLUMN,
        ),
        related_asset_kinds=(AssetKind.DATATABLE,),
        tests=("backend/tests/api/branches/test_tables_preview_branches.py",),
    ),
    _processing_cap(
        "transform_run",
        label="Transform Run",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.SUB_ASSET,
            ProvenanceGranularity.PROPERTY,
            ProvenanceGranularity.ACTION,
        ),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.TRANSFORM_STEP,
            LocatorType.TABLE_ROW,
            LocatorType.TABLE_COLUMN,
            LocatorType.TABLE_CELL,
        ),
        related_asset_kinds=(AssetKind.TRANSFORM, AssetKind.DATATABLE),
        tests=("backend/tests/api/pipelines/test_transform_execution_lineage.py",),
    ),
    _processing_cap(
        "spreadsheet_materialize",
        label="Spreadsheet Materialization",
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
        ),
        related_asset_kinds=(AssetKind.SPREADSHEET_WORKSPACE, AssetKind.DATATABLE),
        tests=("backend/tests/api/tabular/test_spreadsheet_workspace_materialize.py",),
    ),
    _processing_cap(
        "document_workspace_materialize",
        label="Document Workspace Materialization",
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
        tests=("backend/tests/unit/tabular/test_workspace_materialization.py",),
    ),
    _processing_cap(
        "workflow_agent_task",
        label="Workflow Agent Task",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.ACTION),
        locator_types=(LocatorType.WHOLE_ASSET, LocatorType.WORKFLOW_RUN_OUTPUT),
        related_asset_kinds=(
            AssetKind.WORKFLOW_AUTOMATION,
            AssetKind.DOCUMENT,
            AssetKind.FILE,
            AssetKind.DATATABLE,
            AssetKind.DOCUMENT_WORKSPACE,
        ),
        tests=("backend/tests/unit/agent/test_managed_pipeline_agent_task_runtime.py",),
    ),
    _processing_cap(
        "project_branch_merge",
        label="Project Branch Merge",
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.ACTION),
        locator_types=(LocatorType.WHOLE_ASSET, LocatorType.ACTION_COMMAND),
        related_asset_kinds=(
            AssetKind.ENTITY,
            AssetKind.DATATABLE,
            AssetKind.FILE,
            AssetKind.TABULAR_ONTOLOGY_MAPPING,
            AssetKind.WORKFLOW_AUTOMATION,
        ),
        tests=("backend/tests/api/branches/test_project_branch_merge.py",),
    ),
    _processing_cap(
        "manual_citation_write",
        label="Manual Citation Write",
        granularities=(
            ProvenanceGranularity.ASSET,
            ProvenanceGranularity.SUB_ASSET,
            ProvenanceGranularity.PROPERTY,
        ),
        locator_types=(
            LocatorType.WHOLE_ASSET,
            LocatorType.DOCUMENT_POSITION,
            LocatorType.TABLE_CELL,
            LocatorType.ENTITY_PROPERTY,
            LocatorType.PUBLISHED_FRAGMENT,
        ),
        related_asset_kinds=(
            AssetKind.DOCUMENT,
            AssetKind.DATATABLE,
            AssetKind.ENTITY,
            AssetKind.PUBLISHED_DATASET,
        ),
        tests=("backend/tests/contracts/lineage/test_manual_citation_contract.py",),
    ),
)


__all__ = [
    "ASSET_GRAPH_PROCESSING_SURFACE_IDS",
    "PROCESSING_JOB_CAPABILITIES",
    "PROCESSING_SURFACE_IDS",
]
