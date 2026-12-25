"""PDF text extraction fallback used when Unstructured PDF extras are absent."""

from __future__ import annotations

import io
import logging
import re
from collections.abc import Callable
from typing import Any, Optional

from backend.core.ingestion.partition_types import Chunk, Element, PartitionResult

logger = logging.getLogger(__name__)

_CHARS_PER_TOKEN = 4
_PDF_MIME_TYPES = {"application/pdf", "application/x-pdf"}

# C0 control chars except TAB (\x09), LF (\x0a), CR (\x0d). NUL
# (\x00) is the load-bearing one — PG ``text``/``varchar`` columns
# reject string literals containing it. The other unprintable
# controls in this set are legal in PG but are PDF-extraction
# noise that bloats the indexed text without value.
_PG_UNSAFE_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def is_pdf(mime_type: str, filename: str) -> bool:
    return (mime_type or "").lower() in _PDF_MIME_TYPES or filename.lower().endswith(".pdf")


def scrub_pg_unsafe(text: str) -> str:
    """Strip characters Postgres ``text``/``varchar`` columns reject.

    PG rejects U+0000 (NUL) anywhere in a string literal. pypdf's
    ``page.extract_text()`` regularly returns NULs that leak from raw
    PDF stream bytes — embedded fonts, compressed content streams, and
    decoder edge cases. When that text reaches a DB INSERT (Document
    body, DocumentChunk content, Entity context_summary, etc.), the
    flush raises ``A string literal cannot contain NUL (0x00)
    characters`` and the whole transaction rolls back, killing every
    pending write for the document — even rows that are themselves
    NUL-clean. Scrub at the extraction boundary so downstream code
    can treat the text as PG-safe without per-call-site guards.

    Tab (\\x09), LF (\\x0a), and CR (\\x0d) are preserved.
    """
    if not text:
        return text
    return _PG_UNSAFE_RE.sub("", text)


def scrub_pg_unsafe_value(value: Any) -> Any:
    """Recursively make a JSON-compatible value safe for PostgreSQL.

    Model responses are retained as checkpoint evidence, so cleaning only the
    final transcription is insufficient: a NUL in a block, review issue, or
    raw response still makes PostgreSQL reject the entire JSONB value. Keys
    are scrubbed as well because PostgreSQL applies the same restriction to
    JSON object keys.
    """

    if isinstance(value, str):
        return scrub_pg_unsafe(value)
    if isinstance(value, dict):
        return {
            scrub_pg_unsafe(str(key)): scrub_pg_unsafe_value(nested)
            for key, nested in value.items()
        }
    if isinstance(value, list):
        return [scrub_pg_unsafe_value(item) for item in value]
    if isinstance(value, tuple):
        return [scrub_pg_unsafe_value(item) for item in value]
    return value


def partition_pdf_with_pypdf(
    data: bytes,
    mime_type: str,
    filename: str,
    *,
    chunk_size_tokens: int,
    chunk_overlap_tokens: int,
    count_tokens: Callable[[str], int],
    quality_filter: Callable[[str, str, str], bool],
) -> Optional[PartitionResult]:
    """Extract page text with pypdf and preserve page-level lineage metadata."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        logger.warning("pypdf is unavailable for PDF fallback on %s: %s", filename, exc)
        return None

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as exc:
                logger.warning(
                    "pypdf could not decrypt %s with an empty password: %s",
                    filename,
                    exc,
                )
                return None
    except Exception as exc:
        logger.warning("pypdf could not open %s: %s", filename, exc)
        return None

    elements = _extract_page_elements(reader, filename)
    parser = "pypdf"
    if not elements:
        logger.info("pypdf yielded zero text elements for %s; trying page-level OCR", filename)
        from backend.core.ingestion.pdf_ocr_fallback import (
            extract_pdf_page_elements_with_tesseract,
        )

        ocr_result = extract_pdf_page_elements_with_tesseract(
            data,
            filename,
            page_count=len(reader.pages),
            scrub_text=scrub_pg_unsafe,
        )
        if ocr_result is None:
            return PartitionResult(
                elements=[],
                chunks=[],
                metadata_json={"skip_reason": "ocr_unavailable", "parser": "pypdf"},
            )
        if ocr_result.failed_pages:
            logger.warning(
                "OCR did not complete every page of %s; refusing partial extraction "
                "(failed pages: %s)",
                filename,
                ocr_result.failed_pages,
            )
            return None
        elements = ocr_result.elements
        parser = "tesseract_ocr"
        if not elements:
            return PartitionResult(
                elements=[],
                chunks=[],
                metadata_json={
                    "skip_reason": "zero_elements",
                    "parser": parser,
                },
            )

    joined = "\n".join(element.text for element in elements)
    if not quality_filter(joined, mime_type, filename):
        return PartitionResult(
            elements=elements,
            chunks=[],
            metadata_json={
                "skip_reason": "quality_filter",
                "structure_summary": _structure_summary(elements, []),
            },
        )

    chunks = chunk_page_elements(
        elements,
        chunk_size_tokens=chunk_size_tokens,
        chunk_overlap_tokens=chunk_overlap_tokens,
        count_tokens=count_tokens,
    )
    return PartitionResult(
        elements=elements,
        chunks=chunks,
        metadata_json={"structure_summary": _structure_summary(elements, chunks, parser=parser)},
    )


def _extract_page_elements(reader: Any, filename: str) -> list[Element]:
    elements: list[Element] = []
    page_count = len(reader.pages)
    for page_index, page in enumerate(reader.pages):
        page_number = page_index + 1
        try:
            text = scrub_pg_unsafe(page.extract_text() or "").strip()
        except Exception as exc:
            logger.warning(
                "pypdf failed to extract page %d from %s: %s",
                page_number,
                filename,
                exc,
            )
            text = ""
        if not text:
            continue
        elements.append(
            Element(
                element_id=f"pypdf-page-{page_number}",
                index=len(elements),
                element_type="NarrativeText",
                text=text,
                text_as_html=None,
                parent_element_id=None,
                section_path=[],
                page_number=page_number,
                metadata_json={
                    "source": "pypdf",
                    "page_number": page_number,
                    "page_count": page_count,
                },
            )
        )
    return elements


def chunk_page_elements(
    elements: list[Element],
    *,
    chunk_size_tokens: int,
    chunk_overlap_tokens: int,
    count_tokens: Callable[[str], int],
    chunking_strategy: str = "pypdf_page_text",
) -> list[Chunk]:
    max_chars = chunk_size_tokens * _CHARS_PER_TOKEN
    overlap_chars = chunk_overlap_tokens * _CHARS_PER_TOKEN
    chunks: list[Chunk] = []
    for element in elements:
        for piece in _split_text_for_chunk_budget(element.text, max_chars, overlap_chars):
            chunks.append(
                Chunk(
                    text=piece,
                    index=len(chunks),
                    token_count=count_tokens(piece),
                    metadata_json={
                        "chunking_strategy": chunking_strategy,
                        "mapping_status": "mapped",
                        "section_path": element.section_path,
                        "element_ids": [element.element_id],
                        "element_indexes": [element.index],
                        "element_types": [element.element_type],
                        "page_numbers": [element.page_number],
                        "unstructured_metadata": {},
                    },
                )
            )
    return chunks


def _split_text_for_chunk_budget(text: str, max_chars: int, overlap_chars: int) -> list[str]:
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    chunks: list[str] = []
    start = 0
    overlap = min(max(0, overlap_chars), max_chars // 2)
    while start < len(cleaned):
        end = min(start + max_chars, len(cleaned))
        if end < len(cleaned):
            boundary = cleaned.rfind("\n\n", start, end)
            if boundary <= start:
                boundary = cleaned.rfind(". ", start, end)
            if boundary <= start:
                boundary = cleaned.rfind(" ", start, end)
            if boundary > start:
                end = boundary + (1 if cleaned[boundary] == " " else 0)
        chunk_text = cleaned[start:end].strip()
        if chunk_text:
            chunks.append(chunk_text)
        if end >= len(cleaned):
            break
        start = max(end - overlap, start + 1)
    return chunks


def _structure_summary(
    elements: list[Element], chunks: list[Chunk], *, parser: str = "pypdf"
) -> dict[str, Any]:
    pages = sorted({element.page_number for element in elements if element.page_number is not None})
    return {
        "parser": parser,
        "chunking_strategy": "pypdf_page_text",
        "element_count": len(elements),
        "chunk_count": len(chunks),
        "element_type_counts": {"NarrativeText": len(elements)} if elements else {},
        "page_count": len(pages),
        "pages": pages,
        "table_count": 0,
        "outline": [],
        "outline_truncated": False,
    }
