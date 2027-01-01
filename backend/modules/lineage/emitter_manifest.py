"""Static manifest for low-level lineage/materialization emitters.

The deterministic audit test scans production Python for calls that can
create asset edges, asset materialization rows, citation edges, or
``*.materialized`` trigger events. Every discovered call site must be
listed here with the lineage surface that owns its provenance contract.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from backend.modules.lineage.capabilities import LineageSurfaceKind
from backend.modules.lineage.emitter_manifest_processing import processing_emitter_manifest


class EmitterCallKind(StrEnum):
    RECORD_ASSET_EDGES_BULK = "record_asset_edges_bulk"
    INSERT_ASSET_EDGES_BULK = "insert_asset_edges_bulk"
    RECORD_EDGE = "record_edge"
    RECORD_MATERIALIZATION = "record_materialization"
    RECORD_CITATIONS = "record_citations"
    MATERIALIZED_DOMAIN_EVENT = "materialized_domain_event"


@dataclass(frozen=True, kw_only=True)
class LineageEmitterManifestEntry:
    site_id: str
    call_kind: EmitterCallKind
    surface_kind: LineageSurfaceKind
    surface_id: str
    locator_contract: str
    event_contract: str


def _entry(
    site_id: str,
    *,
    call_kind: EmitterCallKind,
    surface_kind: LineageSurfaceKind,
    surface_id: str,
    locator_contract: str,
    event_contract: str = "provenance_envelope",
) -> LineageEmitterManifestEntry:
    return LineageEmitterManifestEntry(
        site_id=site_id,
        call_kind=call_kind,
        surface_kind=surface_kind,
        surface_id=surface_id,
        locator_contract=locator_contract,
        event_contract=event_contract,
    )


LINEAGE_EMITTER_MANIFEST: tuple[LineageEmitterManifestEntry, ...] = (
    *processing_emitter_manifest(_entry, EmitterCallKind, LineageSurfaceKind),
    _entry(
        "backend/core/ingestion/connector_files.py::upsert_connector_file::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.ASSET_KIND,
        surface_id="file",
        locator_contract=(
            "asset-level archived connector copy to its stable connector root file identity"
        ),
    ),
    _entry(
        "backend/modules/library/transfers/copy_spreadsheet.py::_record_binding::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.WORKSPACE_MODULE,
        surface_id="spreadsheet",
        locator_contract=(
            "source datatable to spreadsheet workspace, or source workbook file to "
            "spreadsheet workspace, re-recorded for a library copy that keeps the binding"
        ),
    ),
    _entry(
        "backend/api/admin/governance/deidentify.py::deidentify_document::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.ASSET_KIND,
        surface_id="document",
        locator_contract="whole document derivative edge",
    ),
    _entry(
        "backend/api/managed_pipelines/transform_helpers.py::_copy_transform_for_pipeline_node::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.ASSET_KIND,
        surface_id="transform",
        locator_contract="source transform to copied pipeline transform",
    ),
    _entry(
        "backend/api/research/conversations.py::_record_conversation_attachment_lineage::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.ASSET_KIND,
        surface_id="conversation",
        locator_contract="conversation-level chat attachment to materialized asset",
    ),
    _entry(
        "backend/core/agent/agent_project_assets.py::record_generated_workflow_asset::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.AGENT_CONTROL_TOOL,
        surface_id="control_workflow_automation",
        locator_contract=(
            "conversation-level agent build to generated pipeline definition locator"
        ),
    ),
    _entry(
        "backend/core/agent/agent_project_assets.py::record_generated_file_asset::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.AGENT_CONTROL_TOOL,
        surface_id="materialize_artifact",
        locator_contract="conversation-level agent build to generated file original-blob locator",
    ),
    _entry(
        "backend/core/agent/generated_file_revision.py::revise_generated_file_asset::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.AGENT_CONTROL_TOOL,
        surface_id="materialize_artifact",
        locator_contract=(
            "conversation turn locator to in-place revised generated file original-blob locator"
        ),
    ),
    _entry(
        "backend/core/agent/agent_project_assets.py::_record_context_asset_edges_to_file::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.AGENT_CONTROL_TOOL,
        surface_id="materialize_artifact",
        locator_contract="conversation context asset to generated file original-blob locator",
    ),
    _entry(
        "backend/core/agent/artifact_source_edges.py::_record_source_edges_for_artifact::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.AGENT_CONTROL_TOOL,
        surface_id="run_python",
        locator_contract=(
            "consulted/cited session source (chunk locator preserved) to "
            "delivered artifact, tagged edge_metadata.source_category"
        ),
    ),
    _entry(
        "backend/core/agent/run_python/deliver_table.py::deliver_session_table::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.AGENT_CONTROL_TOOL,
        surface_id="run_python",
        locator_contract="input asset to output asset: conversation to generated DataTable",
    ),
    _entry(
        "backend/core/agent/agent_project_assets.py::_record_context_asset_edges::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.AGENT_CONTROL_TOOL,
        surface_id="control_workflow_automation",
        locator_contract="chat context asset to generated pipeline definition locator",
    ),
    _entry(
        (
            "backend/modules/managed_pipelines/agent_task_network_update_tool.py"
            "::AgentTaskNetworkUpdateTool.execute::record_edge:1"
        ),
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.AGENT_CONTROL_TOOL,
        surface_id="update_network_workspace",
        locator_contract="project entity to network workspace pin locator",
    ),
    _entry(
        "backend/modules/files/document_promotion.py::promote_document::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.ASSET_KIND,
        surface_id="file",
        locator_contract="whole document derivative edge from promoted file",
    ),
    _entry(
        "backend/api/files/promote.py::_promote_to_video::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.ASSET_KIND,
        surface_id="video",
        locator_contract="source file to registered video asset",
    ),
    _entry(
        "backend/modules/files/table_promotion.py::promote_file_to_tables::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.ASSET_KIND,
        surface_id="file",
        locator_contract="whole file promoted to extracted datatable table_index locator",
    ),
    _entry(
        "backend/modules/assets/video_workspace_open.py::create_video_workspace::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.WORKSPACE_MODULE,
        surface_id="video",
        locator_contract="registered video to its time-addressed workspace",
    ),
    _entry(
        "backend/api/document_workspaces/helpers.py::_add_source_workspace::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.WORKSPACE_MODULE,
        surface_id="document_workspace",
        locator_contract="source document to workspace",
    ),
    _entry(
        "backend/api/network/workspaces.py::create_network_workspace::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.WORKSPACE_MODULE,
        surface_id="network",
        locator_contract="source mapping to workspace",
    ),
    _entry(
        "backend/api/network/workspaces.py::pin_entity_to_workspace::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.WORKSPACE_MODULE,
        surface_id="network",
        locator_contract="entity to network pin locator",
    ),
    _entry(
        "backend/api/spreadsheet_workspace/crud/create.py::create_spreadsheet_workspace::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.WORKSPACE_MODULE,
        surface_id="spreadsheet",
        locator_contract="source datatable to spreadsheet workspace",
    ),
    _entry(
        "backend/api/spreadsheet_workspace/crud/create.py::create_spreadsheet_workspace::record_edge:2",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.WORKSPACE_MODULE,
        surface_id="spreadsheet",
        locator_contract="source workbook file to spreadsheet workspace",
    ),
    _entry(
        "backend/core/agent/provenance.py::record_agent_action::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.AGENT_CONTROL_TOOL,
        surface_id="agent_provenance",
        locator_contract="conversation action locator to target asset locator",
    ),
    _entry(
        "backend/core/agent/provenance.py::record_asset_ref_citations::record_citations:1",
        call_kind=EmitterCallKind.RECORD_CITATIONS,
        surface_kind=LineageSurfaceKind.AGENT_CONTROL_TOOL,
        surface_id="agent_provenance",
        locator_contract="agent source refs to generated target",
    ),
    _entry(
        "backend/core/agent/provenance.py::record_direct_generation::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.AGENT_CONTROL_TOOL,
        surface_id="agent_provenance",
        locator_contract="conversation generation locator to target asset locator",
    ),
    _entry(
        "backend/modules/web_corpus/sync.py::_sync_fetch::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.ASSET_KIND,
        surface_id="web_corpus",
        locator_contract="input asset to output asset: web corpus fetch to document",
    ),
    _entry(
        "backend/modules/web_corpus/table_asset_materializer.py::_record_lineage::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.ASSET_KIND,
        surface_id="web_corpus",
        locator_contract="input asset to output asset: web corpus table to datatable",
    ),
    _entry(
        "backend/modules/web_corpus/table_asset_materializer.py::_record_lineage::record_edge:2",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.ASSET_KIND,
        surface_id="web_corpus",
        locator_contract="source document table-index locator to materialized datatable",
    ),
    _entry(
        "backend/modules/managed_pipelines/runs/finalization.py::record_workflow_output_lineage_edge::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.WORKSPACE_MODULE,
        surface_id="workflow_automation",
        locator_contract="successful workflow run node output locator to output asset",
        event_contract="function outputs use agent emitter and ai provenance",
    ),
    _entry(
        "backend/modules/managed_pipelines/runs/step_lineage.py::record_runs_edges::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.WORKSPACE_MODULE,
        surface_id="workflow_automation",
        locator_contract="successful workflow run node locator to the step asset it executed",
    ),
    _entry(
        "backend/modules/modeling/run_lineage.py::_record_model_lineage_edge::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.ASSET_KIND,
        surface_id="model",
        locator_contract="pinned input/output Data Table transaction to model lifecycle asset",
    ),
    _entry(
        "backend/modules/modeling/artifact_versions.py::record_file_lineage.lineage::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.ASSET_KIND,
        surface_id="model",
        locator_contract="uploaded code bundle file to the model whose version it became",
    ),
    _entry(
        "backend/core/publishing/backfill.py::_backfill_one::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.ASSET_KIND,
        surface_id="published_dataset",
        locator_contract="publication parent edge",
    ),
    _entry(
        "backend/core/publishing/backfill.py::_backfill_one::record_edge:2",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.ASSET_KIND,
        surface_id="published_dataset",
        locator_contract="source asset to publication",
    ),
    _entry(
        "backend/core/publishing/service.py::publish::record_edge:1",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.ASSET_KIND,
        surface_id="published_dataset",
        locator_contract="publication parent edge",
    ),
    _entry(
        "backend/core/publishing/service.py::publish::record_edge:2",
        call_kind=EmitterCallKind.RECORD_EDGE,
        surface_kind=LineageSurfaceKind.ASSET_KIND,
        surface_id="published_dataset",
        locator_contract="source asset to publication",
    ),
    _entry(
        "backend/modules/ontology/entity_evidence.py::cite_entity_evidence_files::record_citations:1",
        call_kind=EmitterCallKind.RECORD_CITATIONS,
        surface_kind=LineageSurfaceKind.ASSET_KIND,
        surface_id="entity",
        locator_contract="entity media property locator citing project files",
    ),
)

LINEAGE_EMITTER_MANIFEST_BY_SITE = {entry.site_id: entry for entry in LINEAGE_EMITTER_MANIFEST}

__all__ = [
    "EmitterCallKind",
    "LINEAGE_EMITTER_MANIFEST",
    "LINEAGE_EMITTER_MANIFEST_BY_SITE",
    "LineageEmitterManifestEntry",
]
