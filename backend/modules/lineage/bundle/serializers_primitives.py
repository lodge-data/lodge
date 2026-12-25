"""Primitive asset serializers for lineage bundle export."""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.core.auth.base import AuthUser
from backend.models.documents.documents import DocumentChunk
from backend.modules.lineage.bundle.serializers_common import (
    SerializedAsset,
    SerializeError,
    _enum_value,
    _json_bytes,
    _maybe_str,
)


def _serialize_document(session: Session, asset: Any) -> SerializedAsset:
    """Reconstruct the document body by concatenating chunks in
    ``chunk_index`` order. Chunks live in ``document_chunks``; the
    ordering reproduces the original ingestion sequence."""
    chunks = session.scalars(
        select(DocumentChunk)
        .where(col(DocumentChunk.document_id) == asset.id)
        .order_by(col(DocumentChunk.chunk_index).asc())
    ).all()
    if not chunks:
        # Document ingested but no chunks materialized (e.g. extraction
        # failed). Emit a stub so the file still exists in the bundle;
        # the title + metadata still belong in the manifest entry.
        body = f"(no extracted text for document {asset.id})"
    else:
        body = "\n\n".join(c.content for c in chunks)
    header = f"# {asset.title}\n\n"
    return SerializedAsset(".txt", (header + body).encode("utf-8"))


def _serialize_entity(session: Session, asset: Any) -> SerializedAsset:
    """JSON-serialize the entity row's content-bearing columns.

    The bundle FILE outlives the request and is readable by anyone it is handed
    to, so it carries only what the exporter may export. The row was read on
    the governed session, so its ``properties`` hold open values only.
    Restricted values are added where the exporter may read them, then every
    field restricted for ``export`` is withheld.
    """
    from backend.modules.ontology.record_rendering import render_entity

    payload = render_entity(session, asset, operation="export")
    if payload is None:
        raise SerializeError(f"entity {asset.id} is not exportable")
    return SerializedAsset(".json", _json_bytes(payload))


def _serialize_file(_session: Session, asset: Any) -> SerializedAsset:
    """Original uploaded bytes from object storage at ``blob_key``.

    The file asset's canonical content IS the stored blob, emitted
    with the original filename's extension so the recipient opens it
    natively. Register-only file assets (``blob_key == ""``) track
    externally-held files whose bytes were never stored; those fall
    back to a ``.txt`` stub describing the registration, mirroring
    the no-chunks document fallback above.
    """
    blob_key = getattr(asset, "blob_key", None) or ""
    filename = getattr(asset, "filename", None) or ""
    suffix = Path(filename).suffix
    extension = suffix if re.fullmatch(r"\.[A-Za-z0-9]{1,16}", suffix or "") else ".bin"
    if blob_key:
        from backend.modules.object_storage import (
            ObjectNotFoundError,
            get_object_storage,
        )

        try:
            content = get_object_storage().get(blob_key)
        except ObjectNotFoundError as exc:
            raise SerializeError(
                f"file {asset.id} blob {blob_key!r} missing from object storage"
            ) from exc
        return SerializedAsset(extension, content)
    body = (
        f"(no stored bytes for file {asset.id})\n\n"
        f"filename: {filename}\n"
        f"content_type: {getattr(asset, 'content_type', None)}\n"
        f"size_bytes: {getattr(asset, 'size_bytes', None)}\n"
        f"content_hash: {getattr(asset, 'content_hash', None)}\n"
        "This file asset was registered without uploading its bytes "
        "(external registration), so the bundle carries this stub "
        "instead of the original content.\n"
    )
    return SerializedAsset(".txt", body.encode("utf-8"))


def _serialize_video(session: Session, asset: Any) -> SerializedAsset:
    """Export the source file bytes that are authoritative for a video."""
    from backend.models.file_asset import FileAsset

    source = session.get(FileAsset, asset.source_file_id)
    if (
        source is None
        or source.project_id != asset.project_id
        or source.tenant_id != asset.tenant_id
        or not source.blob_key
    ):
        raise SerializeError(f"video {asset.id} has no accessible stored source file")
    return _serialize_file(session, source)


def _serialize_model(_session: Session, asset: Any) -> SerializedAsset:
    """Export the model's versioned inference and training contract."""
    payload = {
        "id": str(asset.id),
        "project_id": str(asset.project_id),
        "name": asset.name,
        "description": asset.description,
        "task_type": asset.task_type,
        "target_column": asset.target_column,
        "entity_key_column": asset.entity_key_column,
        "event_time_column": asset.event_time_column,
        "input_schema": asset.input_schema,
        "output_schema": asset.output_schema,
        "training_spec": asset.training_spec,
        "release_policy": asset.release_policy,
        "config_version": asset.config_version,
    }
    return SerializedAsset(".json", _json_bytes(payload))


def _serialize_ontology_operation(_session: Session, asset: Any) -> SerializedAsset:
    """Export the operation's proposed action, decision, and result."""
    payload = {
        "id": str(asset.id),
        "project_id": str(asset.project_id),
        "operation_type_id": str(asset.operation_type_id),
        "target_entity_id": str(asset.target_entity_id),
        "target_entity_ids": asset.target_entity_ids,
        "status": asset.status,
        "parameters": asset.parameters,
        "policy_decision": asset.policy_decision,
        "result": asset.result,
        "error": asset.error,
        "source_refs": asset.source_refs,
        "proposed_by": _maybe_str(asset.proposed_by),
        "approved_by": _maybe_str(asset.approved_by),
        "approved_at": asset.approved_at,
        "executed_by": _maybe_str(asset.executed_by),
        "executed_at": asset.executed_at,
    }
    return SerializedAsset(".json", _json_bytes(payload))


def _serialize_tabular_ontology_mapping(_session: Session, asset: Any) -> SerializedAsset:
    """Approved DataTable-to-ontology mapping configuration JSON.

    ``mapping_config`` is the canonical content — it defines how table
    columns project onto entity/relationship types. The source rows
    live in the linked DataTable, which appears separately in the
    lineage walk with its own CSV.
    """
    payload = {
        "id": str(asset.id),
        "project_id": str(getattr(asset, "project_id", None)),
        "datatable_id": str(getattr(asset, "datatable_id", None)),
        "proposal_id": _maybe_str(getattr(asset, "proposal_id", None)),
        "name": getattr(asset, "name", None),
        "version": getattr(asset, "version", None),
        "status": getattr(asset, "status", None),
        "schema_fingerprint": getattr(asset, "schema_fingerprint", None),
        "mapping_config": getattr(asset, "mapping_config", None) or {},
        "approved_by": _maybe_str(getattr(asset, "approved_by", None)),
        "approved_at": getattr(asset, "approved_at", None),
    }
    return SerializedAsset(".json", _json_bytes(payload))


def _serialize_connector(_session: Session, asset: Any) -> SerializedAsset:
    """Connector metadata safe for lineage exports.

    Credentials are intentionally excluded. ``config_json`` can contain source
    selectors or folder identifiers, so the bundle keeps only operational
    metadata needed to identify the lineage root.
    """

    payload = {
        "id": str(asset.id),
        "project_id": str(getattr(asset, "project_id", None)),
        "connector_type": getattr(asset, "connector_type", None),
        "display_name": getattr(asset, "display_name", None),
        "status": getattr(asset, "status", None),
        "last_sync_at": getattr(asset, "last_sync_at", None),
        "consecutive_failures": getattr(asset, "consecutive_failures", None),
        "last_error_at": getattr(asset, "last_error_at", None),
        "last_error_kind": getattr(asset, "last_error_kind", None),
    }
    return SerializedAsset(".json", _json_bytes(payload))


def _serialize_transform(_session: Session, asset: Any) -> SerializedAsset:
    """Transform source code. Extension reflects the language so the
    file opens naturally in the user's editor. The ``kind`` column drives the choice."""
    source = getattr(asset, "source_code", None) or ""
    kind_value = getattr(asset, "kind", None)
    kind_str = _enum_value(kind_value) or ""
    if kind_str == "sql":
        ext = ".sql"
    elif kind_str == "python":
        ext = ".py"
    else:
        ext = ".txt"
    header_lines = [
        f"-- Transform: {getattr(asset, 'display_name', asset.id)}"
        if ext == ".sql"
        else f"# Transform: {getattr(asset, 'display_name', asset.id)}",
        "",
    ]
    return SerializedAsset(ext, ("\n".join(header_lines) + source).encode("utf-8"))


# Cap on rows written into a single datatable CSV. Tables with more
# rows than this get truncated; the manifest entry records the
# truncation so the recipient knows the file is partial.
_DATATABLE_ROW_CAP = 100_000


def _serialize_datatable(session: Session, asset: Any, *, exporter: AuthUser) -> SerializedAsset:
    """Export the table's rows as CSV through the governed export selection.

    The selection runs as ``exporter``: it emits only the rows that viewer may
    export, every column they can read, and refuses outright when one of those
    columns is export-restricted, so a CSV is never silently missing a column.
    Internal columns (``__row_id`` and friends) are plumbing, never exported.
    Rows beyond ``_DATATABLE_ROW_CAP`` are omitted to keep the bundle bounded.
    """
    from backend.core.tables.access.governor import ReadGovernor
    from backend.core.tables.ingestion.column_schema import is_internal_column
    from backend.modules.permissions.data_access.export_admission import open_table_export

    columns = ReadGovernor.for_table(session, asset).visible_columns(
        [
            str(column["name"])
            for column in asset.columns or []
            if not is_internal_column(str(column["name"]))
        ]
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(columns)
    try:
        with open_table_export(
            session, asset, exporter, columns=None, limit=_DATATABLE_ROW_CAP
        ) as selection:
            for batch in selection:
                for row in batch.values.to_pylist():
                    writer.writerow([row.get(c) for c in columns])
    except HTTPException as exc:
        raise SerializeError(f"datatable {asset.id} is not exportable: {exc.detail}") from exc
    return SerializedAsset(".csv", buf.getvalue().encode("utf-8"))
