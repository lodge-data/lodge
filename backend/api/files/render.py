"""Preview rendering routes for project file assets."""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.config import settings
from backend.core.auth.base import AuthUser

from .access import readable_file_or_404
from .common import read_blob

router = APIRouter()

_MAX_RENDER_PAGES = 40
_RENDER_DPI = 132


@router.get("/{file_id}/render")
def render_file_pages(
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Render a document file to page images for in-chat full preview."""
    with get_session() as session:
        file_asset = readable_file_or_404(session, project_id, file_id, user)
        if file_asset.size_bytes > settings.max_upload_bytes:
            raise HTTPException(status_code=413, detail="File is too large to preview")
        content = read_blob(
            file_asset.blob_key,
            tenant_id=file_asset.tenant_id,
            project_id=project_id,
        )
        if len(content) > settings.max_upload_bytes:
            raise HTTPException(status_code=413, detail="File is too large to preview")
        content_type = (file_asset.content_type or "").lower()
        filename = (file_asset.filename or "").lower()

    from backend.core.wopi.pdf_preview import (
        PdfRasterizeError,
        PdfRasterizeUnavailable,
        pdf_page_count,
        rasterize_pdf_pages,
    )

    is_pdf = content_type == "application/pdf" or filename.endswith(".pdf")
    try:
        if is_pdf:
            pdf_bytes = content
        else:
            from backend.core.wopi.uno_client import (
                UnoSidecarError,
                UnoSidecarUnavailable,
                convert,
            )

            try:
                source_ext = Path(filename).suffix.lstrip(".") or "docx"
                pdf_bytes = convert(content, to_format="pdf", from_format=source_ext)
            except (UnoSidecarUnavailable, UnoSidecarError) as exc:
                raise HTTPException(
                    status_code=503,
                    detail=f"Document renderer is unavailable: {exc}",
                ) from exc
        total = pdf_page_count(pdf_bytes)
        images = rasterize_pdf_pages(pdf_bytes, dpi=_RENDER_DPI, max_pages=_MAX_RENDER_PAGES)
    except (PdfRasterizeUnavailable, PdfRasterizeError) as exc:
        raise HTTPException(status_code=503, detail=f"Page renderer is unavailable: {exc}") from exc
    return {"pages": images, "total_pages": total, "truncated": total > len(images)}


@router.get("/{file_id}/workbook")
def file_workbook_snapshot(
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Import a spreadsheet file into a read-only Univer workbook snapshot."""
    with get_session() as session:
        file_asset = readable_file_or_404(session, project_id, file_id, user)
        if file_asset.size_bytes > settings.max_upload_bytes:
            raise HTTPException(status_code=413, detail="Workbook is too large to preview")
        content = read_blob(
            file_asset.blob_key,
            tenant_id=file_asset.tenant_id,
            project_id=project_id,
        )
        if len(content) > settings.max_upload_bytes:
            raise HTTPException(status_code=413, detail="Workbook is too large to preview")
        filename = file_asset.filename or "workbook.xlsx"
        content_type = file_asset.content_type or ""

    from backend.core.spreadsheets.importer import (
        SpreadsheetImportError,
        import_source_workbook,
    )

    try:
        imported = import_source_workbook(
            data=content,
            filename=filename,
            mime_type=content_type,
            workbook_name=filename,
        )
    except SpreadsheetImportError as exc:
        raise HTTPException(status_code=422, detail=f"Workbook could not be opened: {exc}") from exc
    return {"snapshot": imported.state_json}
