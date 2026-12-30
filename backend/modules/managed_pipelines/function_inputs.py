"""Input hydration for generated function nodes."""

from __future__ import annotations

import uuid
from base64 import b64encode
from typing import Any

from sqlmodel import Session, col, select

import backend.modules.managed_pipelines.graph.execution as _execution_graph
from backend.core.ontology.branch_scope import branch_scope_clause, visible_scoped_row_or_none
from backend.core.tables.storage.tiered_read import TieredReadError, open_row_stream, read_rows
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document
from backend.models.file_asset import FileAsset
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.function_staged_tables import (
    STAGE_TABLE_KEY,
    StagedTables,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.object_storage import project_storage_scope
from backend.modules.object_storage.factory import get_object_storage

# Blobs at or below this size are base64-inlined into the function context JSON.
# Larger blobs are staged on disk by the function runtime (see
# function_runtime._stage_input_blobs) and exposed to the function as a
# ``staged_path`` it opens directly, avoiding a ~33% base64 inflation and the
# memory cost of carrying the bytes through the context JSON.
_MAX_INLINE_BLOB_BYTES = 25 * 1024 * 1024
# Hard ceiling for a single staged input. Bounds disk + the function's own
# read; well above typical corpus shards but not unbounded.
_MAX_STAGED_BLOB_BYTES = 512 * 1024 * 1024

# Marker key the runtime resolves: payload[STAGE_BLOB_KEY] = {"blob_key", "filename"}.
STAGE_BLOB_KEY = "_stage_blob"
_STAGE_KEYS = frozenset({STAGE_BLOB_KEY, STAGE_TABLE_KEY})


def function_inputs(
    session: Session,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    *,
    all_connector_documents: bool = False,
    staged_tables: StagedTables | None = None,
) -> list[dict[str, Any]]:
    """Hydrate a function node's inputs.

    ``all_connector_documents`` (a run started with ``reprocess_all_documents``)
    replaces a connector upstream's changed documents with every document of
    that connector, so an edited function can backfill over its history.

    With ``staged_tables``, a table too large to hold in memory is written
    there and its entry carries a marker instead of ``rows``.
    """
    # Blobs live under the project's tenant prefix, and storage fails closed
    # without a scope. A run with a user actor inherits one; a scheduled run
    # has none, so every document input read failed as "unavailable".
    with project_storage_scope(project.tenant_id, project.id):
        return _function_inputs(
            session,
            project,
            definition_node,
            run_nodes,
            all_connector_documents=all_connector_documents,
            staged_tables=staged_tables,
        )


def _function_inputs(
    session: Session,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    *,
    all_connector_documents: bool = False,
    staged_tables: StagedTables | None = None,
) -> list[dict[str, Any]]:
    inputs: list[dict[str, Any]] = _static_input_assets(
        session,
        project,
        definition_node.config,
        staged_tables=staged_tables,
    )
    for dep in definition_node.dependencies or []:
        dep_key = str(dep.get("node_key") or "")
        upstream = run_nodes.get(dep_key)
        if upstream is None:
            continue
        connector_id = (
            _upstream_connector_id(upstream.output_assets) if all_connector_documents else None
        )
        if connector_id is not None:
            inputs.extend(_connector_document_inputs(session, project, dep_key, connector_id))
        for index, asset in enumerate(upstream.output_assets or []):
            if not isinstance(asset, dict):
                continue
            if connector_id is not None and asset.get("asset_kind") == AssetKind.DOCUMENT.value:
                continue  # already included with the rest of the connector's documents
            entry = {"upstream_node_key": dep_key, **_without_stage_marker(asset)}
            if asset.get("asset_kind") == AssetKind.DATATABLE.value:
                entry.update(
                    _datatable_input_payload(
                        session,
                        project,
                        asset_id=asset.get("asset_id"),
                        staged_tables=staged_tables,
                    )
                )
            elif asset.get("asset_kind") == AssetKind.DOCUMENT.value:
                if asset.get("content_base64"):
                    entry.setdefault("has_original_blob", True)
                else:
                    entry.update(
                        _document_input_payload(
                            session,
                            project,
                            asset_id=asset.get("asset_id"),
                            index=index,
                        )
                    )
            elif asset.get("asset_kind") == AssetKind.FILE.value:
                if asset.get("content_base64"):
                    entry.setdefault("has_original_blob", True)
                else:
                    entry.update(
                        _file_input_payload(
                            session,
                            project,
                            asset_id=asset.get("asset_id"),
                            index=index,
                        )
                    )
            inputs.append(entry)
    return inputs


# A reprocess run inlines every document; bound it so one request cannot pull
# an unbounded corpus into a single function context.
_MAX_REPROCESS_DOCUMENTS = 5000


def _upstream_connector_id(output_assets: list[Any] | None) -> uuid.UUID | None:
    for asset in output_assets or []:
        if isinstance(asset, dict) and asset.get("asset_kind") == "ingestion_job":
            try:
                return uuid.UUID(str(asset.get("connector_id")))
            except (TypeError, ValueError):
                return None
    return None


def _connector_document_inputs(
    session: Session,
    project: Project,
    dep_key: str,
    connector_id: uuid.UUID,
) -> list[dict[str, Any]]:
    connector = visible_scoped_row_or_none(session, ConnectorConfig, connector_id)
    if connector is None or connector.project_id != project.id:
        raise ManagedPipelineValidationError("upstream connector is outside project scope")
    ids = session.exec(
        select(Document.id)
        .where(
            Document.project_id == project.id,
            Document.connector_config_id == connector_id,
            col(Document.deleted_at).is_(None),
            col(Document.archived_at).is_(None),
            branch_scope_clause(Document),
        )
        .order_by(col(Document.created_at))
        .limit(_MAX_REPROCESS_DOCUMENTS + 1)
    ).all()
    if len(ids) > _MAX_REPROCESS_DOCUMENTS:
        raise ManagedPipelineValidationError(
            f"reprocess covers more than {_MAX_REPROCESS_DOCUMENTS} documents"
        )
    return [
        {
            "upstream_node_key": dep_key,
            "asset_kind": AssetKind.DOCUMENT.value,
            "asset_id": str(document_id),
            **_document_input_payload(session, project, asset_id=str(document_id), index=index),
        }
        for index, document_id in enumerate(ids)
    ]


def _without_stage_marker(raw: dict[str, Any]) -> dict[str, Any]:
    """Copy a stored input entry without any staging marker it carries.

    ``STAGE_BLOB_KEY`` names an object-storage key the subprocess fetches with
    no project check, and ``STAGE_TABLE_KEY`` a table this run staged, so only
    the payload builders below may set them. Node config and upstream outputs
    are authored by agents and API callers; a blob marker arriving through them
    would read any blob in storage.
    """
    return {key: value for key, value in raw.items() if key not in _STAGE_KEYS}


def _static_input_assets(
    session: Session,
    project: Project,
    config: dict[str, Any],
    *,
    staged_tables: StagedTables | None = None,
) -> list[dict[str, Any]]:
    raw_assets = config.get("static_input_assets")
    if not isinstance(raw_assets, list):
        return []
    inputs: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_assets):
        if not isinstance(raw, dict):
            continue
        asset = _without_stage_marker(raw)
        asset_kind = str(asset.get("asset_kind") or "")
        asset_id = asset.get("asset_id")
        if asset_kind == AssetKind.DATATABLE.value:
            entry = {"upstream_node_key": "__static_input__", **asset}
            entry.update(
                _datatable_input_payload(
                    session,
                    project,
                    asset_id=asset_id,
                    staged_tables=staged_tables,
                )
            )
            inputs.append(entry)
            continue
        if asset_kind == AssetKind.DOCUMENT.value:
            inputs.append(
                {
                    "upstream_node_key": "__static_input__",
                    **asset,
                    **_document_input_payload(
                        session,
                        project,
                        asset_id=asset_id,
                        index=index,
                    ),
                }
            )
            continue
        if asset_kind == AssetKind.FILE.value:
            inputs.append(
                {
                    "upstream_node_key": "__static_input__",
                    **asset,
                    **_file_input_payload(
                        session,
                        project,
                        asset_id=asset_id,
                        index=index,
                    ),
                }
            )
            continue
        inputs.append({"upstream_node_key": "__static_input__", **asset})
    return inputs


def _datatable_input_payload(
    session: Session,
    project: Project,
    *,
    asset_id: Any,
    staged_tables: StagedTables | None = None,
) -> dict[str, Any]:
    try:
        datatable_id = uuid.UUID(str(asset_id))
    except (TypeError, ValueError) as exc:
        raise ManagedPipelineValidationError("datatable input asset_id must be a UUID") from exc
    datatable = session.get(DataTable, datatable_id)
    if (
        datatable is None
        or datatable.project_id != project.id
        or (datatable.tenant_id is not None and datatable.tenant_id != project.tenant_id)
    ):
        raise ManagedPipelineValidationError("datatable input is outside project scope")
    try:
        if staged_tables is None:
            result = read_rows(session, datatable, limit=None)
            columns = result.columns
            source: str = result.source
            rows: dict[str, Any] = {"rows": result.rows}
        else:
            with open_row_stream(session, datatable) as stream:
                columns, source = stream.columns, stream.source
                rows = staged_tables.payload(stream.iter_batches())
    except TieredReadError as exc:
        raise ManagedPipelineValidationError("datatable input rows are unavailable") from exc
    row_count = datatable.row_count if isinstance(datatable.row_count, int) else None
    return {
        "display_name": datatable.display_name or datatable.source_filename,
        "columns": columns,
        **rows,
        "row_count": row_count,
        "rows_truncated": False,
        "row_limit": None,
        "read_source": source,
    }


def _document_input_payload(
    session: Session,
    project: Project,
    *,
    asset_id: Any,
    index: int,
) -> dict[str, Any]:
    try:
        document_id = uuid.UUID(str(asset_id))
    except (TypeError, ValueError) as exc:
        raise ManagedPipelineValidationError(
            f"static input asset {index} document asset_id must be a UUID"
        ) from exc
    document = session.get(Document, document_id)
    if (
        document is None
        or document.project_id != project.id
        or (document.tenant_id is not None and document.tenant_id != project.tenant_id)
    ):
        raise ManagedPipelineValidationError("document input is outside project scope")
    payload = {
        "display_name": document.title,
        "mime_type": document.mime_type,
        "chunk_count": document.chunk_count,
        "processing_status": document.processing_status,
        "has_original_blob": bool(document.original_blob_key),
        "read_hint": (
            "Inspect this document with control_document_workspace action=read_text "
            f"and source_document_id={document.id}."
        ),
    }
    if document.original_blob_key:
        payload.update(
            _blob_input_fields(
                blob_key=document.original_blob_key,
                filename=_document_blob_filename(document, index),
                size_hint=None,
                kind="document",
            )
        )
    return payload


def _document_blob_filename(document: Document, index: int) -> str:
    title = (document.title or "").strip()
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in title)
    return safe or f"document_{index}.bin"


def _blob_input_fields(
    *,
    blob_key: str,
    filename: str,
    size_hint: int | None,
    kind: str,
) -> dict[str, Any]:
    """Inline a small blob as base64, or mark a large one for disk staging.

    ``size_hint`` (the stored asset size) lets us decide without fetching: only
    blobs over the inline threshold are fetched here, and even then only to stage
    them via a marker the runtime resolves to ``staged_path``. Truly oversized
    blobs are rejected rather than carried as an unbounded read.
    """
    storage = get_object_storage()
    # Trust the stored size when present to avoid fetching small blobs twice; fall
    # back to a fetch only when the size is unknown (documents lack a size column).
    if size_hint is not None and size_hint <= _MAX_INLINE_BLOB_BYTES:
        try:
            content = storage.get(blob_key)
        except Exception as exc:  # noqa: BLE001
            raise ManagedPipelineValidationError(f"{kind} input blob is unavailable") from exc
        return {
            "content_base64": b64encode(content).decode("ascii"),
            "size_bytes": len(content),
        }
    if size_hint is not None and size_hint > _MAX_STAGED_BLOB_BYTES:
        raise ManagedPipelineValidationError(
            f"{kind} input exceeds {_MAX_STAGED_BLOB_BYTES} byte limit"
        )
    # Unknown size or above the inline threshold: fetch to measure, then either
    # inline (small) or stage (large). The bytes are not carried in the payload.
    try:
        content = storage.get(blob_key)
    except Exception as exc:  # noqa: BLE001
        raise ManagedPipelineValidationError(f"{kind} input blob is unavailable") from exc
    if len(content) > _MAX_STAGED_BLOB_BYTES:
        raise ManagedPipelineValidationError(
            f"{kind} input exceeds {_MAX_STAGED_BLOB_BYTES} byte limit"
        )
    if len(content) <= _MAX_INLINE_BLOB_BYTES:
        return {
            "content_base64": b64encode(content).decode("ascii"),
            "size_bytes": len(content),
        }
    return {
        "size_bytes": len(content),
        "staged_input": True,
        STAGE_BLOB_KEY: {"blob_key": blob_key, "filename": filename},
    }


def _file_input_payload(
    session: Session,
    project: Project,
    *,
    asset_id: Any,
    index: int,
) -> dict[str, Any]:
    try:
        file_id = uuid.UUID(str(asset_id))
    except (TypeError, ValueError) as exc:
        raise ManagedPipelineValidationError(
            f"static input asset {index} file asset_id must be a UUID"
        ) from exc
    file_asset = session.get(FileAsset, file_id)
    if (
        file_asset is None
        or file_asset.project_id != project.id
        or (file_asset.tenant_id is not None and file_asset.tenant_id != project.tenant_id)
    ):
        raise ManagedPipelineValidationError("file input is outside project scope")
    payload = {
        "display_name": file_asset.name,
        "filename": file_asset.filename,
        "content_type": file_asset.content_type,
        "size_bytes": file_asset.size_bytes,
        "has_original_blob": bool(file_asset.blob_key),
        "read_hint": (
            "Use run_python action=list_files, then read the staged "
            f"inputs/{file_asset.filename or 'file.bin'} file with the appropriate "
            "native library."
        ),
    }
    if file_asset.blob_key:
        payload.update(
            _blob_input_fields(
                blob_key=file_asset.blob_key,
                filename=file_asset.filename or f"file_{index}.bin",
                size_hint=file_asset.size_bytes,
                kind="file",
            )
        )
    return payload


__all__ = ["function_inputs"]
