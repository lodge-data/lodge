"""Promoting an agent-delivered tabular file output into a DataTable."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from sqlmodel import Session

from backend.core.tables.ingestion.core import (
    compute_content_hash,
    create_table_from_dataframe,
    parse_file,
)
from backend.models.automation import WorkflowAgentTask
from backend.models.file_asset import FileAsset
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.object_storage import get_object_storage


def _promoted_datatable_output(
    session: Session,
    *,
    project: Project,
    task: WorkflowAgentTask,
    run_node: ManagedPipelineRunNode,
    file_asset_id: uuid.UUID | None,
) -> dict[str, Any] | None:
    if file_asset_id is None or not _output_contract_prefers_datatable(task.output_contract or {}):
        return None
    file_asset = session.get(FileAsset, file_asset_id)
    if file_asset is None or file_asset.project_id != project.id:
        return None
    filename = file_asset.filename or file_asset.name or "agent-output.csv"
    try:
        content = get_object_storage().get(file_asset.blob_key)
        dataframe = parse_file(content, filename)
    except Exception:
        return None
    output_identity = hashlib.sha256(
        f"{run_node.id}:{file_asset.id}:{filename}".encode("utf-8")
    ).hexdigest()[:12]
    datatable = create_table_from_dataframe(
        session,
        project.id,
        display_name=_datatable_display_name(file_asset.name or filename),
        df=dataframe,
        source_filename=filename,
        content_hash=compute_content_hash(content),
        physical_name_hint=f"agent_task_{output_identity}_{run_node.node_key}",
        materialization_context={
            "producer_kind": "managed_pipeline_agent_task",
            "producer_id": str(run_node.run_id),
            "managed_pipeline_run_id": str(run_node.run_id),
            "managed_pipeline_run_node_id": str(run_node.id),
            "managed_pipeline_definition_id": str(run_node.definition_id),
            "managed_pipeline_node_key": run_node.node_key,
            "workflow_agent_task_id": str(task.id),
            "workflow_agent_task_name": task.name,
            "project_id": str(project.id),
            "source_file_asset_id": str(file_asset.id),
        },
    )
    from backend.models.pipelines import ManagedPipelineRun
    from backend.modules.managed_pipelines.runs.finalization import (
        record_workflow_output_lineage_edge,
        stamp_run_node_locator_fields,
    )
    from backend.modules.managed_pipelines.runtime.artifact_access import protect_produced_artifact

    run = session.get(ManagedPipelineRun, run_node.run_id)
    if run is None:
        raise ValueError("The table's producing pipeline run is unavailable")
    produced = {"asset_kind": "datatable", "asset_id": str(datatable.id)}
    record_workflow_output_lineage_edge(
        session, run, stamp_run_node_locator_fields(produced, run_node)
    )
    protect_produced_artifact(session, project, run_node, produced, written=True)
    return {
        "datatable_id": datatable.id,
        "display_name": datatable.display_name,
        "row_count": datatable.row_count,
        "preview_columns": [
            str(column.get("name"))
            for column in datatable.columns
            if isinstance(column, dict) and column.get("name")
        ],
    }


def _datatable_display_name(name: str) -> str:
    base = name.rsplit(".", 1)[0].strip() or "Agent table output"
    return base[:256]


def _output_contract_prefers_datatable(output_contract: dict[str, Any]) -> bool:
    asset_kind = output_contract.get("asset_kind")
    if isinstance(asset_kind, str) and asset_kind.strip().lower() == AssetKind.DATATABLE.value:
        return True
    deliverable = output_contract.get("deliverable")
    if isinstance(deliverable, str) and "table" in deliverable.lower():
        return True
    required = output_contract.get("required_outputs")
    if isinstance(required, list):
        return any("table" in str(item).lower() for item in required)
    return False


__all__ = [
    "_datatable_display_name",
    "_output_contract_prefers_datatable",
    "_promoted_datatable_output",
]
