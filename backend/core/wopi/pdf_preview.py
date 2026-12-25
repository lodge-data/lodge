"""Rasterize leading PDF pages to inline-friendly data URLs.

Shared by the document-workspace render preview and the run_python
verify_document loop; callers wrap the typed failures in their own
semantics (silent thumbnail fallback vs. diagnostic note).
"""

from __future__ import annotations

import base64
from io import BytesIO


class PdfRasterizeUnavailable(RuntimeError):
    """pdf2image/poppler is not installed on this host."""


class PdfRasterizeError(RuntimeError):
    """The PDF could not be rasterized (malformed bytes, poppler failure)."""


def pdf_page_count(pdf_bytes: bytes) -> int:
    """Total page count of the PDF, via poppler's pdfinfo."""
    try:
        from pdf2image import pdfinfo_from_bytes
    except Exception as exc:  # noqa: BLE001 - import availability check
        raise PdfRasterizeUnavailable(
            "page rasterizer (poppler/pdf2image) is not installed"
        ) from exc
    try:
        return int(pdfinfo_from_bytes(pdf_bytes)["Pages"])
    except Exception as exc:  # noqa: BLE001 - poppler failures are opaque
        raise PdfRasterizeError(str(exc)) from exc


def rasterize_pdf_pages(
    pdf_bytes: bytes, *, dpi: int, max_pages: int, first_page: int = 1
) -> list[str]:
    """``max_pages`` pages from ``first_page`` as ``data:image/png;base64`` URLs.

    ``first_page`` is 1-based and lets a caller page through a document
    longer than one preview window (inspecting a source PDF page by page)
    rather than seeing only its opening pages.

    A page that fails to encode is skipped; whole-document failures raise
    the typed errors above.
    """
    try:
        from pdf2image import convert_from_bytes
    except Exception as exc:  # noqa: BLE001 - import availability check
        raise PdfRasterizeUnavailable(
            "page rasterizer (poppler/pdf2image) is not installed"
        ) from exc
    start = max(1, first_page)
    try:
        pages = convert_from_bytes(
            pdf_bytes,
            dpi=dpi,
            first_page=start,
            last_page=start + max_pages - 1,
            fmt="png",
        )
    except Exception as exc:  # noqa: BLE001 - poppler failures are opaque
        raise PdfRasterizeError(str(exc)) from exc
    images: list[str] = []
    for page in pages:
        buffer = BytesIO()
        try:
            page.save(buffer, format="PNG")
        except Exception:  # noqa: BLE001 - skip an unencodable page
            continue
        encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
        images.append(f"data:image/png;base64,{encoded}")
    return images
