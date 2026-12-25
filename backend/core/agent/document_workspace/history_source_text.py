"""Source-document blob text extraction helpers for history_actions.

Split out of history_actions.py (move-only): used by
``_read_source_document_text`` when a source ``Document`` has no
extracted chunks and the raw blob must be decoded on the fly.
"""

from __future__ import annotations

from io import BytesIO

from backend.models.documents.documents import Document


def _extract_source_blob_text(source: Document) -> str:
    try:
        from backend.modules.object_storage.factory import get_object_storage

        data = get_object_storage().get(source.original_blob_key or "")
    except Exception as exc:
        raise RuntimeError("source document blob could not be read") from exc
    mime_type = (source.mime_type or "").lower()
    title = (source.title or source.source_path or "").lower()
    if (
        mime_type
        == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        or title.endswith(".docx")
    ):
        return _extract_docx_text(data)
    if mime_type == "application/pdf" or title.endswith(".pdf"):
        return _extract_pdf_text(data)
    if mime_type.startswith("text/") or title.endswith((".txt", ".md", ".csv", ".json")):
        return _decode_text_blob(data)
    return ""


def _extract_docx_text(data: bytes) -> str:
    try:
        from docx import Document as DocxDocument

        doc = DocxDocument(BytesIO(data))
    except Exception as exc:
        raise RuntimeError("source DOCX text extraction failed") from exc
    parts: list[str] = []
    for paragraph in doc.paragraphs:
        text = paragraph.text.strip()
        if text:
            parts.append(text)
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n\n".join(parts)


def _extract_pdf_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader

        reader = PdfReader(BytesIO(data))
        pages = [(page.extract_text() or "").strip() for page in reader.pages[:100]]
    except Exception as exc:
        raise RuntimeError("source PDF text extraction failed") from exc
    return "\n\n".join(page for page in pages if page)


def _decode_text_blob(data: bytes) -> str:
    for encoding in ("utf-8", "utf-16", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise RuntimeError("source text blob could not be decoded")
