"""Parsing agent-delivered CSV/JSON files into row-bundle output assets."""

from __future__ import annotations

import csv
import io
import json
import uuid
from typing import Any

from sqlmodel import Session

from backend.models.automation import WorkflowAgentTask
from backend.models.communications.conversations import Conversation
from backend.models.file_asset import FileAsset
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.typed_io import PRIMITIVE_ASSET_BUNDLE
from backend.modules.object_storage import ObjectStorageError, get_object_storage


def _agent_output_row_bundle(
    session: Session,
    *,
    project: Project,
    asset: dict[str, Any],
    asset_id: uuid.UUID,
    run_node: ManagedPipelineRunNode,
    task: WorkflowAgentTask,
    conversation: Conversation,
) -> dict[str, Any] | None:
    """Parse agent-delivered row handoff files into runtime row bundles.

    Agent task outputs that feed a governed consumer are not ordinary
    reports. The agent materializes a CSV/JSON file for auditability, but the
    downstream runtime needs a primitive row bundle with role
    ``ontology_entities``. The role is explicit to avoid treating arbitrary
    generated CSVs as action inputs.
    """

    if asset.get("asset_kind") != AssetKind.FILE.value:
        return None
    raw_metadata = asset.get("metadata")
    metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
    # Explicit non-default roles are typed row handoffs. The generic delivery
    # role remains an ordinary artifact and cannot accidentally feed an action.
    role = str(metadata.get("role") or "").strip()
    if not role or role == "agent_generated_artifact":
        return None
    file_asset = session.get(FileAsset, asset_id)
    if file_asset is None or file_asset.project_id != project.id:
        return None
    rows = _rows_from_output_file(file_asset)
    if rows is None:
        return None
    return {
        "asset_kind": PRIMITIVE_ASSET_BUNDLE,
        "asset_id": None,
        "role": role,
        "display_name": file_asset.name,
        "rows": rows,
        "row_count": len(rows),
        "run_node_id": str(run_node.id),
        "agent_task_id": str(task.id),
        "conversation_id": str(conversation.id),
        "materialized": True,
        "source": "agent_delivered_row_bundle",
        "source_asset_id": str(file_asset.id),
        "filename": file_asset.filename,
    }


def _agent_output_datatable_row_bundle(
    session: Session,
    *,
    project: Project,
    asset: dict[str, Any],
    asset_id: uuid.UUID,
    run_node: ManagedPipelineRunNode,
    task: WorkflowAgentTask,
    conversation: Conversation,
) -> dict[str, Any] | None:
    """Hydrate an explicitly typed deliver_table output for downstream nodes."""

    if asset.get("asset_kind") != AssetKind.DATATABLE.value:
        return None
    raw_metadata = asset.get("metadata")
    metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
    role = str(metadata.get("role") or "").strip()
    if not role or role == "agent_generated_table":
        return None

    from backend.core.tables.storage.tiered_read import read_rows
    from backend.models.tables.data_tables import DataTable

    table = session.get(DataTable, asset_id)
    if table is None or table.project_id != project.id or table.tenant_id != project.tenant_id:
        return None
    rows = read_rows(session, table).rows
    return {
        "asset_kind": PRIMITIVE_ASSET_BUNDLE,
        "asset_id": None,
        "role": role,
        "display_name": table.display_name,
        "rows": rows,
        "row_count": len(rows),
        "run_node_id": str(run_node.id),
        "agent_task_id": str(task.id),
        "conversation_id": str(conversation.id),
        "materialized": True,
        "source": "agent_delivered_datatable_row_bundle",
        "source_asset_id": str(table.id),
    }


def _rows_from_output_file(file_asset: FileAsset) -> list[dict[str, Any]] | None:
    filename = (file_asset.filename or file_asset.name or "").lower()
    content_type = (file_asset.content_type or "").lower()
    if not (
        filename.endswith(".csv")
        or filename.endswith(".json")
        or content_type in {"text/csv", "application/json"}
    ):
        return None
    try:
        content = get_object_storage().get(file_asset.blob_key)
    except ObjectStorageError:
        return None
    text = content.decode("utf-8-sig", errors="replace")
    if filename.endswith(".json") or content_type == "application/json":
        return _rows_from_json_text(text)
    return _rows_from_csv_text(text)


def _rows_from_json_text(text: str) -> list[dict[str, Any]] | None:
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    raw_rows = parsed.get("rows") if isinstance(parsed, dict) else parsed
    if not isinstance(raw_rows, list):
        return None
    return [row for row in raw_rows if isinstance(row, dict)]


def _rows_from_csv_text(text: str) -> list[dict[str, Any]]:
    reader = csv.DictReader(io.StringIO(text))
    rows: list[dict[str, Any]] = []
    for raw_row in reader:
        row = {
            key: _coerce_csv_cell(value)
            for key, value in raw_row.items()
            if key is not None and value not in (None, "")
        }
        if row:
            rows.append(row)
    return rows


def _coerce_csv_cell(value: str) -> Any:
    stripped = value.strip()
    if not stripped:
        return ""
    if stripped[0] in "[{":
        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            return stripped
    return stripped


__all__ = [
    "_agent_output_datatable_row_bundle",
    "_agent_output_row_bundle",
]
