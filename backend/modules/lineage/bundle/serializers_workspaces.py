"""Workspace and structured asset serializers for lineage bundle export."""

from __future__ import annotations

import io
import logging
from typing import Any

from sqlmodel import Session, col, select

from backend.modules.lineage.bundle.serializers_common import (
    SerializedAsset,
    _conversation_message_metadata,
    _enum_value,
    _json_bytes,
    _maybe_str,
)

logger = logging.getLogger(__name__)


def _serialize_document_workspace(_session: Session, asset: Any) -> SerializedAsset:
    """Canonical document-workspace content is the Collabora docx
    blob at ``DocumentWorkspace.blob_key`` (object storage). Fetch
    that and emit ``.docx`` — the recipient opens it in Word /
    LibreOffice without any conversion. Falls back to a Markdown
    rendition of ``materialized_text`` when the blob is unreachable
    (e.g. the workspace was never docx-published, or object storage
    is mid-failover)."""
    blob_key = getattr(asset, "blob_key", None)
    if blob_key:
        try:
            from backend.modules.object_storage import (
                ObjectNotFoundError,
                get_object_storage,
            )

            content = get_object_storage().get(blob_key)
            return SerializedAsset(".docx", content)
        except ObjectNotFoundError:
            logger.warning(
                "document_workspace %s blob_key %s not found; falling back to text",
                asset.id,
                blob_key,
            )
        except Exception:  # noqa: BLE001
            logger.exception(
                "document_workspace %s blob fetch failed; falling back to text",
                asset.id,
            )
    text_body = getattr(asset, "materialized_text", None) or ""
    name = getattr(asset, "name", None) or str(asset.id)
    payload = f"# {name}\n\n{text_body}"
    return SerializedAsset(".md", payload.encode("utf-8"))


def _serialize_network_mapping(_session: Session, asset: Any) -> SerializedAsset:
    """Mapping configuration JSON. The mapping itself is metadata —
    the actual graph rows live in the linked node/edge DataTables,
    which appear separately in the lineage walk and get their own
    CSV files via ``_serialize_datatable``."""
    payload = {
        "id": str(asset.id),
        "display_name": getattr(asset, "display_name", None),
        "project_id": str(getattr(asset, "project_id", None)),
        "source_transform_id": _maybe_str(getattr(asset, "source_transform_id", None)),
        "node_table_id": _maybe_str(getattr(asset, "node_table_id", None)),
        "edge_table_id": _maybe_str(getattr(asset, "edge_table_id", None)),
        "settings_json": getattr(asset, "settings_json", None) or {},
    }
    return SerializedAsset(".json", _json_bytes(payload))


def _serialize_network_workspace(_session: Session, asset: Any) -> SerializedAsset:
    """Workspace settings + source discriminator. Live node/edge
    materialization would require a compute pass (entity graph or
    mapping resolution) that v1 doesn't run inline — the linked
    entities + mapping appear in the lineage walk as their own
    assets, each with their own canonical content."""
    payload = {
        "id": str(asset.id),
        "name": getattr(asset, "name", None),
        "project_id": str(getattr(asset, "project_id", None)),
        "source_type": _enum_value(getattr(asset, "source_type", None)),
        "mapping_id": _maybe_str(getattr(asset, "mapping_id", None)),
        "settings_json": getattr(asset, "settings_json", None) or {},
    }
    return SerializedAsset(".json", _json_bytes(payload))


def _serialize_app_workspace(_session: Session, asset: Any) -> SerializedAsset:
    """Export the complete authored source tree and dependency declarations."""
    payload = {
        "id": str(asset.id),
        "project_id": str(asset.project_id),
        "name": asset.name,
        "description": asset.description,
        "revision": asset.revision,
        "source_files": asset.source_files,
        "source_directories": asset.source_directories,
        "dependencies": asset.dependencies,
    }
    return SerializedAsset(".json", _json_bytes(payload))


def _serialize_ontology_workspace(_session: Session, asset: Any) -> SerializedAsset:
    """Export authored workspace settings; ontology records are linked assets."""
    payload = {
        "id": str(asset.id),
        "project_id": str(asset.project_id),
        "name": asset.name,
        "description": asset.description,
        "settings_json": asset.settings_json,
    }
    return SerializedAsset(".json", _json_bytes(payload))


def _serialize_video_workspace(_session: Session, asset: Any) -> SerializedAsset:
    """Export the full transcript and time-addressed observations."""
    payload = {
        "id": str(asset.id),
        "project_id": str(asset.project_id),
        "video_id": str(asset.video_id),
        "name": asset.name,
        "description": asset.description,
        "transcript_text": asset.transcript_text,
        "annotations": asset.annotations_json,
        "settings_json": asset.settings_json,
    }
    return SerializedAsset(".json", _json_bytes(payload))


def _serialize_spreadsheet_workspace(_session: Session, asset: Any) -> SerializedAsset:
    """Convert Univer's ``IWorkbookData`` state into a real ``.xlsx``
    file the recipient can open in Excel / LibreOffice / Numbers.
    Walks the state's ``sheets`` map and writes each sheet's
    ``cellData`` (row -> col -> {v: value, ...}) into an openpyxl
    workbook. Formulas (``f``) take precedence over values when
    present; styles are intentionally dropped in v1 (cell
    presentation is downstream of the data export the user actually
    needs for analysis or audit).
    """
    import openpyxl

    state = getattr(asset, "state_json", None) or {}
    sheets = state.get("sheets") if isinstance(state, dict) else None
    wb = openpyxl.Workbook()
    # Drop the default sheet — we'll add named ones from state.
    default_sheet = wb.active
    if default_sheet is not None:
        wb.remove(default_sheet)

    if isinstance(sheets, dict) and sheets:
        # Preserve the user-defined sheet order when available
        # (Univer carries it in ``sheetOrder``); otherwise iterate
        # the dict insertion order.
        order = state.get("sheetOrder") if isinstance(state, dict) else None
        sheet_ids = (
            [sid for sid in order if isinstance(sid, str) and sid in sheets]
            if isinstance(order, list)
            else list(sheets.keys())
        )
        for sheet_id in sheet_ids:
            sheet_data = sheets.get(sheet_id)
            if not isinstance(sheet_data, dict):
                continue
            title = sheet_data.get("name") or sheet_id
            # openpyxl restricts sheet names to 31 chars and forbids
            # ``[]:*?/\``. Sanitize so the export doesn't crash on
            # user-chosen sheet names.
            ws = wb.create_sheet(title=_sanitize_sheet_name(str(title)))
            cell_data = sheet_data.get("cellData")
            if not isinstance(cell_data, dict):
                continue
            for row_key, cols in cell_data.items():
                if not isinstance(cols, dict):
                    continue
                row_idx = _to_int_or_none(row_key)
                if row_idx is None:
                    continue
                for col_key, cell in cols.items():
                    if not isinstance(cell, dict):
                        continue
                    col_idx = _to_int_or_none(col_key)
                    if col_idx is None:
                        continue
                    # Univer row/col are 0-indexed; openpyxl is 1-indexed.
                    value = cell.get("f") if cell.get("f") else cell.get("v")
                    if value is None:
                        continue
                    # openpyxl auto-detects formulas via the leading
                    # "=" so we write them as plain strings.
                    ws.cell(row=row_idx + 1, column=col_idx + 1, value=value)
    else:
        # Empty state — create a single blank sheet so the file is
        # still a valid xlsx the recipient can open.
        wb.create_sheet(title="Sheet1")

    buf = io.BytesIO()
    wb.save(buf)
    return SerializedAsset(".xlsx", buf.getvalue())


def _serialize_workflow_automation(session: Session, asset: Any) -> SerializedAsset:
    """Automation workflow definition: graph nodes + triggers JSON.

    The definition row plus its node and trigger rows are the
    canonical content — they fully describe what the workflow does.
    Operation/agent-task source code referenced by node configs is
    reviewable through the workflow surfaces; node configs carry the
    references (operation ids, connector ids), never credentials.
    """
    from backend.modules.managed_pipelines.definitions.state import (
        definition_to_parts,
        rows_to_node_specs,
        rows_to_trigger_specs,
    )

    nodes, triggers = definition_to_parts(session, asset)
    payload = {
        "id": str(asset.id),
        "project_id": str(getattr(asset, "project_id", None)),
        "name": getattr(asset, "name", None),
        "description": getattr(asset, "description", None),
        "status": getattr(asset, "status", None),
        "workspace_kind": getattr(asset, "workspace_kind", None),
        "active_version": getattr(asset, "active_version", None),
        "retry_policy": getattr(asset, "retry_policy", None),
        "freshness_policy": getattr(asset, "freshness_policy", None),
        "nodes": [spec.model_dump(mode="json") for spec in rows_to_node_specs(nodes)],
        "triggers": [spec.model_dump(mode="json") for spec in rows_to_trigger_specs(triggers)],
    }
    return SerializedAsset(".json", _json_bytes(payload))


def _serialize_published_dataset(_session: Session, asset: Any) -> SerializedAsset:
    """Frozen publication payload. ``payload`` is JSONB assembled by
    the source-specific PublishAdapter at publish time, so emitting it
    verbatim already reproduces the canonical published artifact for
    every source_type."""
    payload = {
        "id": str(asset.id),
        "name": getattr(asset, "name", None),
        "project_id": str(getattr(asset, "project_id", None)),
        "source_type": _enum_value(getattr(asset, "source_type", None)),
        "source_id": _maybe_str(getattr(asset, "source_id", None)),
        "payload": getattr(asset, "payload", None) or {},
    }
    return SerializedAsset(".json", _json_bytes(payload))


def _serialize_conversation(session: Session, asset: Any) -> SerializedAsset:
    """Conversation transcript for lineage bundle evidence.

    ``conversation`` is backend-only for catalog/gallery purposes, but
    lineage edges can legitimately point to it when an agent answer cites
    sources. Bundle export therefore still needs canonical materialized
    content instead of an opaque internal-error stub.
    """
    from backend.models.communications.conversations import Message

    messages = session.scalars(
        select(Message)
        .where(col(Message.conversation_id) == asset.id)
        .order_by(col(Message.created_at).asc())
    ).all()
    payload = {
        "id": str(asset.id),
        "project_id": str(getattr(asset, "project_id", None)),
        "user_id": str(getattr(asset, "user_id", None)),
        "title": getattr(asset, "title", None),
        "mode": getattr(asset, "mode", None),
        "starred": getattr(asset, "starred", None),
        "seeded_from_artifact_id": _maybe_str(getattr(asset, "seeded_from_artifact_id", None)),
        "seeded_workspace_kind": getattr(asset, "seeded_workspace_kind", None),
        "seeded_workspace_id": _maybe_str(getattr(asset, "seeded_workspace_id", None)),
        "active_tab_id": _maybe_str(getattr(asset, "active_tab_id", None)),
        "created_at": getattr(asset, "created_at", None),
        "updated_at": getattr(asset, "updated_at", None),
        "messages": [
            {
                "id": str(message.id),
                "role": message.role,
                "content": message.content,
                "created_at": message.created_at,
                "updated_at": message.updated_at,
                "metadata": _conversation_message_metadata(message.metadata_json),
            }
            for message in messages
        ],
    }
    return SerializedAsset(".json", _json_bytes(payload))


_INVALID_SHEET_NAME_CHARS = set("[]:*?/\\")


def _sanitize_sheet_name(name: str) -> str:
    """openpyxl rejects sheet names containing ``[]:*?/\\`` and caps
    them at 31 chars. Strip forbidden chars + truncate so any
    user-chosen sheet name produces a valid xlsx file."""
    cleaned = "".join(c for c in name if c not in _INVALID_SHEET_NAME_CHARS)
    cleaned = cleaned.strip() or "Sheet"
    return cleaned[:31]


def _to_int_or_none(value: Any) -> int | None:
    """Univer keys row/col indices as strings in the JSON payload.
    Coerce them safely — non-numeric keys (shouldn't happen but
    user state can be hand-edited) are dropped."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _serialize_ontology_studio(_session: Session, asset: Any) -> SerializedAsset:
    """Export the tool identity without private views or project configuration."""
    return SerializedAsset(
        ".json",
        _json_bytes(
            {
                "id": str(asset.id),
                "project_id": str(asset.id),
                "name": "Ontology Studio",
            }
        ),
    )
