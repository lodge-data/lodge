"""Download helpers for managed-pipeline run node outputs."""

from __future__ import annotations

import json
import uuid
from base64 import b64decode
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from fastapi.responses import Response
from sqlmodel import col, select

from backend.api.managed_pipelines.run_output_download_support import (
    _coerce_uuid,
    _columns_for_rows,
    _csv_bytes,
    _docx_bytes_pdf_response,
    _download_ephemeral_text_output,
    _download_response,
    _file_asset_blob_response,
    _file_docx_pdf_response,
    _get_project_asset,
    _output_preview_text,
    _output_stem,
    _safe_stem,
    _xlsx_bytes,
)
from backend.core.auth.base import AuthUser
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.file_asset import FileAsset
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.document_workspaces.export import (
    ExportError,
    content_type_for,
    export_filename,
    export_workspace,
)
from backend.modules.object_storage import (
    ObjectNotFoundError,
    ObjectStorageError,
    get_object_storage,
)
from backend.modules.permissions.data_access.export_admission import (
    ExportReceipt,
    open_table_disclosure,
    require_document_export,
    require_document_read,
    require_export,
)

NODE_OUTPUT_FORMATS = {
    "csv",
    "docx",
    "html",
    "json",
    "md",
    "original",
    "pdf",
    "txt",
    "xlsx",
}


def download_output_asset(
    session,
    *,
    project_id: uuid.UUID,
    output: dict[str, Any],
    requested_format: str,
    user: AuthUser,
    columns: list[str] | None = None,
    inline: bool = False,
    receipt: ExportReceipt | None = None,
) -> Response:
    """View or export one node output.

    ``receipt`` is the export admission of the run's pipeline: present for a
    download, absent for an inline view. A download of a materialized output
    is additionally admitted on its own asset, so that asset's export
    restrictions apply to exactly what is downloaded. A view that produces a
    type which cannot be shown inline raises ``ExportRequired``.
    """
    asset_kind = str(output.get("asset_kind") or "")
    if columns is not None and asset_kind != AssetKind.DATATABLE.value:
        raise HTTPException(status_code=400, detail="Only table outputs accept a column selection")
    if asset_kind == AssetKind.DATATABLE.value:
        return _download_datatable_output(
            session,
            project_id=project_id,
            output=output,
            requested_format=requested_format,
            user=user,
            columns=columns,
            inline=inline,
            receipt=receipt,
        )
    if asset_kind == AssetKind.DOCUMENT_WORKSPACE.value:
        return _download_document_workspace_output(
            session,
            project_id=project_id,
            output=output,
            requested_format=requested_format,
            inline=inline,
            receipt=receipt,
        )
    if asset_kind == AssetKind.DOCUMENT.value:
        return _download_document_output(
            session,
            project_id=project_id,
            output=output,
            requested_format=requested_format,
            inline=inline,
            receipt=receipt,
        )
    if asset_kind == AssetKind.FILE.value:
        return _download_file_output(
            session,
            project_id=project_id,
            output=output,
            requested_format=requested_format,
            inline=inline,
            receipt=receipt,
        )
    if requested_format in {"json", "original"}:
        content = json.dumps(output, indent=2, sort_keys=True, default=str).encode("utf-8")
        return _download_response(
            content,
            media_type="application/json",
            filename=f"{_output_stem(output, 'pipeline-output')}.json",
            inline=inline,
            receipt=receipt,
        )
    raise HTTPException(status_code=400, detail="This output cannot be exported in that format")


def _download_datatable_output(
    session,
    *,
    project_id: uuid.UUID,
    output: dict[str, Any],
    requested_format: str,
    user: AuthUser,
    columns: list[str] | None,
    inline: bool = False,
    receipt: ExportReceipt | None = None,
) -> Response:
    if requested_format == "original":
        requested_format = "csv"
    if requested_format not in {"csv", "json", "xlsx"}:
        raise HTTPException(status_code=400, detail="DataTable outputs support CSV, JSON, and XLSX")
    columns_payload = output.get("columns") or output.get("preview_columns")
    table_id = _coerce_uuid(output.get("asset_id") or output.get("source_asset_id"))
    if table_id is not None:
        datatable = _get_project_asset(
            session,
            DataTable,
            asset_id=table_id,
            project_id=project_id,
        )
        if datatable is None:
            raise HTTPException(status_code=404, detail="DataTable output not found")
        rows, columns = _disclosed_table_rows(session, datatable, user, columns, receipt)
    else:
        if columns is not None:
            raise HTTPException(
                status_code=400, detail="This output has no stored table to select columns from"
            )
        rows_payload = output.get("rows")
        if isinstance(rows_payload, list):
            rows = [row for row in rows_payload if isinstance(row, dict)]
            columns = _columns_for_rows(columns_payload, rows)
        elif isinstance(output.get("preview_rows"), list):
            rows = [row for row in output["preview_rows"] if isinstance(row, dict)]
            columns = _columns_for_rows(columns_payload, rows)
        else:
            raise HTTPException(status_code=404, detail="DataTable output has no downloadable rows")
    stem = _output_stem(output, "datatable-output")
    if requested_format == "json":
        return _download_response(
            json.dumps(rows, indent=2, default=str).encode("utf-8"),
            media_type="application/json",
            filename=f"{stem}.json",
            inline=inline,
            receipt=receipt,
        )
    if requested_format == "xlsx":
        return _download_response(
            _xlsx_bytes(columns, rows),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            filename=f"{stem}.xlsx",
            inline=inline,
            receipt=receipt,
        )
    return _download_response(
        _csv_bytes(columns, rows),
        media_type="text/csv; charset=utf-8",
        filename=f"{stem}.csv",
        inline=inline,
        receipt=receipt,
    )


def _disclosed_table_rows(
    session,
    datatable: DataTable,
    user: AuthUser,
    columns: list[str] | None,
    receipt: ExportReceipt | None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Every admitted row of the selected (or every readable) column.

    With a receipt the rows are exported; without one they are only viewed,
    which needs read access.
    """
    rows: list[dict[str, Any]] = []
    names: list[str] | None = list(columns) if columns is not None else None
    with open_table_disclosure(
        session, datatable, user, export=receipt is not None, columns=columns
    ) as disclosure:
        for batch in disclosure.selection:
            if names is None:
                names = list(batch.values.column_names)
            rows.extend(batch.values.to_pylist())
    if names is None:
        from backend.core.tables.access.governor import ReadGovernor
        from backend.core.tables.ingestion.column_schema import is_internal_column

        names = ReadGovernor.for_table(session, datatable).visible_columns(
            [
                str(column["name"])
                for column in datatable.columns
                if not is_internal_column(str(column["name"]))
            ]
        )
    return rows, names


def _download_document_workspace_output(
    session,
    *,
    project_id: uuid.UUID,
    output: dict[str, Any],
    requested_format: str,
    inline: bool = False,
    receipt: ExportReceipt | None = None,
) -> Response:
    if output.get("materialized") is False and _output_preview_text(output):
        return _download_ephemeral_text_output(
            output, requested_format, inline=inline, receipt=receipt
        )
    workspace_id = _coerce_uuid(output.get("asset_id"))
    if workspace_id is None:
        return _download_ephemeral_text_output(output, requested_format)
    workspace = _get_project_asset(
        session,
        DocumentWorkspace,
        asset_id=workspace_id,
        project_id=project_id,
    )
    if workspace is None:
        raise HTTPException(status_code=404, detail="Document workspace output not found")
    if receipt is not None:
        require_export(session, project_id, AssetKind.DOCUMENT_WORKSPACE, workspace.id)
    export_format = (
        "markdown" if requested_format in {"md", "txt", "original"} else requested_format
    )
    if export_format not in {"markdown", "html", "pdf", "docx", "odt"}:
        raise HTTPException(
            status_code=400,
            detail="Document workspace outputs support DOCX, PDF, HTML, Markdown, and TXT",
        )
    try:
        content = export_workspace(workspace, export_format)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ExportError as exc:
        raise HTTPException(
            status_code=503,
            detail="export pipeline temporarily unavailable",
        ) from exc
    filename_format = "txt" if requested_format == "txt" else export_format
    media_type = (
        "text/plain; charset=utf-8"
        if requested_format == "txt"
        else content_type_for(export_format)
    )
    return _download_response(
        content,
        media_type=media_type,
        filename=export_filename(workspace.name, filename_format),
        inline=inline,
        receipt=receipt,
    )


def _download_document_output(
    session,
    *,
    project_id: uuid.UUID,
    output: dict[str, Any],
    requested_format: str,
    inline: bool = False,
    receipt: ExportReceipt | None = None,
) -> Response:
    if output.get("materialized") is False and output.get("asset_id") is None:
        content_base64 = output.get("content_base64")
        if requested_format == "original" and isinstance(content_base64, str):
            try:
                content = b64decode(content_base64, validate=True)
            except Exception as exc:
                raise HTTPException(status_code=422, detail="Output blob is corrupt") from exc
            return _download_response(
                content,
                media_type=str(output.get("content_type") or "application/octet-stream"),
                filename=Path(
                    str(output.get("filename") or _output_stem(output, "document-output")),
                ).name,
                inline=inline,
                receipt=receipt,
            )
        return _download_ephemeral_text_output(
            output, requested_format, inline=inline, receipt=receipt
        )
    document_id = _coerce_uuid(output.get("asset_id"))
    if document_id is None:
        return _download_ephemeral_text_output(
            output, requested_format, inline=inline, receipt=receipt
        )
    document = _get_project_asset(
        session,
        Document,
        asset_id=document_id,
        project_id=project_id,
    )
    if document is None:
        raise HTTPException(status_code=404, detail="Document output not found")
    # Text and original formats both carry every chunk and element.
    if receipt is not None:
        require_document_export(session, project_id, document.id)
    else:
        require_document_read(session, project_id, document.id)
    if requested_format in {"txt", "md"}:
        chunks = session.exec(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document.id)
            .order_by(col(DocumentChunk.chunk_index).asc())
        ).all()
        text = "\n\n".join(chunk.content for chunk in chunks)
        return _download_response(
            text.encode("utf-8"),
            media_type="text/plain; charset=utf-8",
            filename=f"{_safe_stem(document.title)}.{requested_format}",
            inline=inline,
            receipt=receipt,
        )
    if requested_format not in {"original", "docx", "pdf"}:
        raise HTTPException(
            status_code=400,
            detail="Document outputs support original, TXT, and Markdown",
        )
    if not document.original_blob_key:
        raise HTTPException(status_code=404, detail="Original document blob not found")
    try:
        content = get_object_storage().get(document.original_blob_key)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Original document blob not found") from exc
    except ObjectStorageError as exc:
        raise HTTPException(
            status_code=503,
            detail="Original document storage unavailable",
        ) from exc
    filename = Path(str(output.get("filename") or document.source_path or document.title)).name
    return _download_response(
        content,
        media_type=document.mime_type
        or str(output.get("content_type") or "application/octet-stream"),
        filename=filename or _safe_stem(document.title),
        inline=inline,
        receipt=receipt,
    )


def _download_file_output(
    session,
    *,
    project_id: uuid.UUID,
    output: dict[str, Any],
    requested_format: str,
    inline: bool = False,
    receipt: ExportReceipt | None = None,
) -> Response:
    if output.get("materialized") is False and output.get("asset_id") is None:
        if requested_format in {"original", "pdf"}:
            content: bytes | None = None
            content_base64 = output.get("content_base64")
            if isinstance(content_base64, str):
                try:
                    content = b64decode(content_base64, validate=True)
                except Exception as exc:
                    raise HTTPException(status_code=422, detail="Output blob is corrupt") from exc
            else:
                # Large test-run outputs omit the inline base64 payload;
                # stream the archived FileAsset blob under source_asset_id.
                source_id = _coerce_uuid(output.get("source_asset_id"))
                archived = (
                    _get_project_asset(
                        session,
                        FileAsset,
                        asset_id=source_id,
                        project_id=project_id,
                    )
                    if source_id is not None
                    else None
                )
                if archived is not None:
                    if receipt is not None:
                        require_export(session, project_id, AssetKind.FILE, archived.id)
                    if requested_format == "pdf":
                        return _file_docx_pdf_response(
                            archived, output, inline=inline, receipt=receipt
                        )
                    return _file_asset_blob_response(
                        archived, output, inline=inline, receipt=receipt
                    )
            if content is not None:
                if requested_format == "pdf":
                    return _docx_bytes_pdf_response(
                        content,
                        str(output.get("filename") or _output_stem(output, "file-output")),
                        str(output.get("content_type") or ""),
                        inline=inline,
                        receipt=receipt,
                    )
                return _download_response(
                    content,
                    media_type=str(output.get("content_type") or "application/octet-stream"),
                    filename=Path(
                        str(output.get("filename") or _output_stem(output, "file-output"))
                    ).name,
                    inline=inline,
                    receipt=receipt,
                )
        return _download_ephemeral_text_output(
            output, requested_format, inline=inline, receipt=receipt
        )
    file_id = _coerce_uuid(output.get("asset_id"))
    if file_id is None:
        return _download_ephemeral_text_output(
            output, requested_format, inline=inline, receipt=receipt
        )
    file_asset = _get_project_asset(
        session,
        FileAsset,
        asset_id=file_id,
        project_id=project_id,
    )
    if file_asset is None:
        raise HTTPException(status_code=404, detail="File output not found")
    if receipt is not None:
        require_export(session, project_id, AssetKind.FILE, file_asset.id)
    if requested_format in {"txt", "md"}:
        text = file_asset.preview_text or ""
        if not text:
            raise HTTPException(
                status_code=404, detail="No text preview is available for this file"
            )
        suffix = "md" if requested_format == "md" else "txt"
        return _download_response(
            text.encode("utf-8"),
            media_type="text/plain; charset=utf-8",
            filename=f"{_safe_stem(file_asset.name)}.{suffix}",
            inline=inline,
            receipt=receipt,
        )
    if requested_format == "pdf":
        return _file_docx_pdf_response(file_asset, output, inline=inline, receipt=receipt)
    if requested_format not in {"original"}:
        raise HTTPException(
            status_code=400, detail="File outputs support original, TXT, and PDF (for .docx)"
        )
    return _file_asset_blob_response(file_asset, output, inline=inline, receipt=receipt)
