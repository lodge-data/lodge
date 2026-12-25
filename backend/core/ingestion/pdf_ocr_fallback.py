"""Bounded page-level OCR for scanned PDFs.

The normal PDF path remains text extraction through Unstructured or pypdf.
This module is used only when pypdf finds no text at all.  It renders and OCRs
one page at a time so a long scan never expands every page into memory at once.
"""

from __future__ import annotations

import io
import logging
import shutil
import subprocess  # nosec B404
from collections.abc import Callable
from dataclasses import dataclass

from backend.core.ingestion.partition_types import Element

logger = logging.getLogger(__name__)

# The only subprocess is an absolute, locally resolved Tesseract binary with a
# fixed argv; untrusted document bytes are passed through stdin, never the shell.

_OCR_DPI = 200
_OCR_PAGE_TIMEOUT_SECONDS = 120


@dataclass(frozen=True)
class PdfOcrResult:
    """Complete OCR outcome, including every page that failed explicitly."""

    elements: list[Element]
    failed_pages: list[int]


def extract_pdf_page_elements_with_tesseract(
    data: bytes,
    filename: str,
    *,
    page_count: int,
    scrub_text: Callable[[str], str],
) -> PdfOcrResult | None:
    """OCR a scan page-by-page, or return ``None`` when OCR is unavailable."""
    tesseract_path = shutil.which("tesseract")
    if tesseract_path is None:
        logger.warning("tesseract is unavailable; cannot OCR scanned PDF %s", filename)
        return None

    try:
        from pdf2image import convert_from_bytes
    except ImportError as exc:
        logger.warning("pdf2image is unavailable; cannot OCR scanned PDF %s: %s", filename, exc)
        return None

    elements: list[Element] = []
    failed_pages: list[int] = []
    for page_number in range(1, page_count + 1):
        try:
            images = convert_from_bytes(
                data,
                dpi=_OCR_DPI,
                first_page=page_number,
                last_page=page_number,
                fmt="png",
                thread_count=1,
            )
            if len(images) != 1:
                raise RuntimeError(f"renderer returned {len(images)} images")
            rendered = io.BytesIO()
            images[0].save(rendered, format="PNG")
            completed = subprocess.run(  # nosec B603
                [tesseract_path, "stdin", "stdout", "--dpi", str(_OCR_DPI)],
                input=rendered.getvalue(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=True,
                timeout=_OCR_PAGE_TIMEOUT_SECONDS,
            )
            text = scrub_text(completed.stdout.decode("utf-8", errors="replace")).strip()
        except Exception as exc:
            failed_pages.append(page_number)
            logger.warning(
                "OCR failed for page %d/%d of %s: %s",
                page_number,
                page_count,
                filename,
                exc,
            )
            continue

        if not text:
            continue
        elements.append(
            Element(
                element_id=f"tesseract-page-{page_number}",
                index=len(elements),
                element_type="NarrativeText",
                text=text,
                text_as_html=None,
                parent_element_id=None,
                section_path=[],
                page_number=page_number,
                metadata_json={
                    "source": "tesseract_ocr",
                    "page_number": page_number,
                    "page_count": page_count,
                    "dpi": _OCR_DPI,
                },
            )
        )
    return PdfOcrResult(elements=elements, failed_pages=failed_pages)


__all__ = ["PdfOcrResult", "extract_pdf_page_elements_with_tesseract"]
