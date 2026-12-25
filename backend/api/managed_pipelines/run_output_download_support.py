"""Shared response helpers for managed-pipeline output downloads."""

from __future__ import annotations

import csv
import json
import uuid
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from fastapi.responses import Response
from sqlmodel import SQLModel

from backend.core.wopi.seed import WorkspaceSeedError, pandoc_md_to_docx
from backend.models.file_asset import FileAsset
from backend.modules.document_workspaces.export import content_type_for
from backend.modules.object_storage import (
    ObjectNotFoundError,
    ObjectStorageError,
    get_object_storage,
)
from backend.modules.permissions.data_access.export_admission import (
    ExportReceipt,
    attachment_headers,
    inline_headers,
    inline_viewable,
)
from backend.modules.reports.export import markdown_to_pdf


def _download_ephemeral_text_output(
    output: dict[str, Any],
    requested_format: str,
    *,
    inline: bool = False,
    receipt: ExportReceipt | None = None,
) -> Response:
    if requested_format not in {"txt", "md", "json", "original", "docx", "pdf"}:
        raise HTTPException(
            status_code=400,
            detail="This ephemeral output supports DOCX, PDF, TXT, Markdown, and JSON",
        )
    if requested_format == "json":
        content = json.dumps(output, indent=2, sort_keys=True, default=str).encode("utf-8")
        return _download_response(
            content,
            media_type="application/json",
            filename=f"{_output_stem(output, 'pipeline-output')}.json",
            inline=inline,
            receipt=receipt,
        )
    text = str(output.get("preview_text") or output.get("text_preview") or "")
    if not text:
        raise HTTPException(status_code=404, detail="No downloadable output content was persisted")
    if requested_format == "docx":
        try:
            docx_bytes = pandoc_md_to_docx(text)
        except WorkspaceSeedError as exc:
            raise HTTPException(
                status_code=503,
                detail="DOCX export pipeline temporarily unavailable",
            ) from exc
        return _download_response(
            docx_bytes,
            media_type=content_type_for("docx"),
            filename=f"{_output_stem(output, 'pipeline-output')}.docx",
            inline=inline,
            receipt=receipt,
        )
    if requested_format == "pdf":
        pdf_bytes = markdown_to_pdf(_output_stem(output, "pipeline-output"), text)
        return _download_response(
            pdf_bytes,
            media_type=content_type_for("pdf"),
            filename=f"{_output_stem(output, 'pipeline-output')}.pdf",
            inline=inline,
            receipt=receipt,
        )
    suffix = "md" if requested_format == "md" else "txt"
    return _download_response(
        text.encode("utf-8"),
        media_type="text/plain; charset=utf-8",
        filename=f"{_output_stem(output, 'pipeline-output')}.{suffix}",
        inline=inline,
        receipt=receipt,
    )


def _output_preview_text(output: dict[str, Any]) -> str:
    return str(output.get("preview_text") or output.get("text_preview") or "")


def _csv_bytes(columns: list[str], rows: list[dict[str, Any]]) -> bytes:
    buf = StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({column: row.get(column) for column in columns})
    return buf.getvalue().encode("utf-8")


def _xlsx_bytes(columns: list[str], rows: list[dict[str, Any]]) -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Output"
    sheet.append(columns)
    for row in rows:
        sheet.append([row.get(column) for column in columns])
    out = BytesIO()
    workbook.save(out)
    return out.getvalue()


def _columns_for_rows(raw_columns: Any, rows: list[dict[str, Any]]) -> list[str]:
    if isinstance(raw_columns, list):
        explicit_columns = [
            str(column) for column in raw_columns if isinstance(column, str) and column
        ]
        if explicit_columns:
            return explicit_columns
    columns: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                columns.append(str(key))
    return columns


class ExportRequired(Exception):
    """A view request produced content that can only be downloaded.

    The route retries the request as an export, which needs export admission.
    """


def _download_response(
    content: bytes,
    *,
    media_type: str,
    filename: str,
    inline: bool = False,
    receipt: ExportReceipt | None = None,
) -> Response:
    """Inline for a viewable type on request; otherwise only an admitted download.

    Pipeline file outputs carry agent-supplied content types, so inline is
    limited to types a browser cannot run as script in the operator's session.
    """
    safe_filename = Path(filename).name or "pipeline-output.bin"
    if inline and inline_viewable(media_type):
        headers = inline_headers(media_type, safe_filename)
    elif receipt is None:
        raise ExportRequired
    else:
        headers = attachment_headers(receipt, safe_filename)
    headers["Content-Length"] = str(len(content))
    return Response(content=content, media_type=media_type, headers=headers)


def _coerce_uuid(value: Any) -> uuid.UUID | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def _get_project_asset(
    session,
    model: type[SQLModel],
    *,
    asset_id: uuid.UUID,
    project_id: uuid.UUID,
):
    asset = session.get(model, asset_id)
    if asset is None:
        return None
    if getattr(asset, "project_id", None) != project_id:
        return None
    return asset


def _output_stem(output: dict[str, Any], fallback: str) -> str:
    for key in ("filename", "display_name", "role"):
        value = output.get(key)
        if isinstance(value, str) and value.strip():
            return _safe_stem(value)
    return fallback


def _safe_stem(value: str) -> str:
    stem = Path(value).stem or value
    cleaned = "".join(ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in stem.strip())
    return "-".join(part for part in cleaned.split("-") if part)[:80] or "pipeline-output"


_DOCX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _file_docx_pdf_response(
    file_asset: FileAsset,
    output: dict[str, Any],
    *,
    inline: bool = False,
    receipt: ExportReceipt | None = None,
) -> Response:
    """Render a delivered .docx file asset as PDF for in-browser preview."""
    filename = str(output.get("filename") or file_asset.filename or "")
    content_type = file_asset.content_type or str(output.get("content_type") or "")
    try:
        content = get_object_storage().get(file_asset.blob_key)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Original file blob not found") from exc
    except ObjectStorageError as exc:
        raise HTTPException(status_code=503, detail="Original file storage unavailable") from exc
    return _docx_bytes_pdf_response(
        content, filename or file_asset.name, content_type, inline=inline, receipt=receipt
    )


def _docx_bytes_pdf_response(
    content: bytes,
    filename: str,
    content_type: str,
    *,
    inline: bool = False,
    receipt: ExportReceipt | None = None,
) -> Response:
    """Validate a .docx payload and return its PDF render."""
    if content_type != _DOCX_CONTENT_TYPE and not filename.lower().endswith(".docx"):
        raise HTTPException(
            status_code=400, detail="PDF export is only available for .docx file outputs"
        )
    import backend.core.wopi.uno_client as uno_client

    try:
        converted = uno_client.convert(content, to_format="pdf")
    except uno_client.UnoSidecarUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="Document renderer is unavailable; download the original"
        ) from exc
    return _download_response(
        converted,
        media_type="application/pdf",
        filename=f"{_safe_stem(Path(filename).name)}.pdf",
        inline=inline,
        receipt=receipt,
    )


def _file_asset_blob_response(
    file_asset: FileAsset,
    output: dict[str, Any],
    *,
    inline: bool = False,
    receipt: ExportReceipt | None = None,
) -> Response:
    try:
        content = get_object_storage().get(file_asset.blob_key)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Original file blob not found") from exc
    except ObjectStorageError as exc:
        raise HTTPException(status_code=503, detail="Original file storage unavailable") from exc
    return _download_response(
        content,
        media_type=file_asset.content_type
        or str(output.get("content_type") or "application/octet-stream"),
        filename=Path(str(output.get("filename") or file_asset.filename)).name,
        inline=inline,
        receipt=receipt,
    )
