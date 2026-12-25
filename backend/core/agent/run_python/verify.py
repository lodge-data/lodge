"""Render-and-verify a produced document deliverable.

The agent authors a ``.docx`` in its sandbox session, then calls
``run_python`` with ``action=verify_document`` to check it *before*
delivering. This module renders the document to page PNGs via the
LibreOffice UNO sidecar (server-side — the network-isolated sandbox
cannot reach it) and computes a structural report: leftover template
placeholders, empty table cells, section/paragraph counts. The report
gives the agent an objective signal that the deliverable is actually
filled in rather than a 4-line stub.

When the active model is vision-capable, the rendered pages ride back
under ``_vision_images`` so the model can *see* the document and catch
what structure checks miss — unfilled cover text boxes, broken tables,
clipping. The agent loop turns those into image content blocks; a
non-vision model still gets the structural report and the page count.
"""

from __future__ import annotations

import base64
import hashlib
import logging
from io import BytesIO
from pathlib import Path
from typing import Any

from backend.core.agent.run_python.bounded_file import SessionFileReadError, read_bounded_file
from backend.core.agent.run_python.session_executor import MAX_DELIVER_BYTES, resolve_session_file
from backend.core.agent.run_python.verify_pptx import (
    pptx_verify_caption,
    scan_pptx_structure,
)
from backend.core.agent.run_python.verify_signals import (
    EMPTY_CELL_VALUES,
    REPEAT_MIN_CHARS,
    collect_placeholders,
)

logger = logging.getLogger(__name__)

# Leading pages rendered for visual review — bounds tokens and render time.
_MAX_PREVIEW_PAGES = 4
_RENDER_DPI = 110
# Slides render one PDF page each. The model sees an all-slide contact sheet
# plus the leading full-size slides, capped at the agent loop's vision limit
# (MAX_VISION_IMAGES in loop/vision.py, currently 4).
_MAX_PREVIEW_SLIDES = 4
_PPTX_CONTACT_SHEET_DPI = 70
_PPTX_CONTACT_THUMBNAIL = (360, 203)
_PPTX_CONTACT_COLUMNS = 2


#: Formats render-based verification covers. Both go through the same
#: LibreOffice -> PDF -> page-image pipeline; only the structural scan differs.
_VERIFY_SUFFIXES = (".docx", ".pptx")


def verify_document(workdir: Path, relative: str) -> dict[str, Any]:
    """Render + structurally inspect a session .docx or .pptx. Tool result."""
    try:
        source_path = resolve_session_file(workdir, relative)
    except ValueError as exc:
        return {"error": str(exc)}
    suffix = source_path.suffix.lower()
    if suffix not in _VERIFY_SUFFIXES:
        return {
            "error": (
                f"verify_document supports .docx and .pptx; got {source_path.suffix!r}. "
                "It is the pre-delivery gate for a document you authored, and its "
                "structural scan needs those formats. To simply LOOK at a file — a "
                "source PDF, an image, any staged attachment — call "
                "action=inspect_file with the same path; it renders page images for "
                "visual inspection."
            )
        }
    try:
        data = read_bounded_file(source_path, max_bytes=MAX_DELIVER_BYTES)
    except SessionFileReadError as exc:
        return {"error": str(exc)}
    if not data:
        kind = "deck" if suffix == ".pptx" else "document"
        return {"error": f"{relative!r} is empty; finish the {kind} before verifying."}

    if suffix == ".pptx":
        return _verify_pptx_result(relative, data)
    return _verify_docx_result(relative, data)


def _verify_docx_result(relative: str, data: bytes) -> dict[str, Any]:
    structure = scan_docx_structure(data)
    images, total_pages, render_note = render_docx_page_images(data)

    result: dict[str, Any] = {
        "render_hint": "deliverable_verify",
        "ok": True,
        "path": relative,
        "structure": structure,
        # The document's full rendered length, NOT the preview count:
        # previews are capped at _MAX_PREVIEW_PAGES, and downstream
        # length checks (deliver result, completion gates) must see the
        # real page count, not min(pages, cap).
        "rendered_page_count": total_pages,
        # Content identity of the bytes that were verified — the deliver
        # gate matches against this so a post-verify edit can't ship unseen.
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    if render_note:
        result["render_note"] = render_note
    if images:
        result["_vision_images"] = images
        result["_vision_caption"] = _verify_caption(
            structure, total_pages=total_pages, preview_pages=len(images)
        )
    else:
        # No images (renderer unavailable or non-vision path): make the
        # text report self-describing so the model still acts on it.
        result["visual_review"] = (
            "Rendered pages are not available to inspect; rely on the structural "
            "report. Resolve every leftover placeholder and empty cell before delivering."
        )
    return result


def _verify_pptx_result(relative: str, data: bytes) -> dict[str, Any]:
    structure = scan_pptx_structure(data)
    images, total_slides, render_note = render_pptx_page_images(data)

    result: dict[str, Any] = {
        "render_hint": "deliverable_verify",
        "ok": True,
        "path": relative,
        "structure": structure,
        # One PDF page per slide, so this is the deck's true slide count
        # (previews cap at _MAX_PREVIEW_SLIDES). Downstream length/completion
        # gates read the real count, not the previewed subset.
        "rendered_page_count": total_slides,
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    if render_note:
        result["render_note"] = render_note
    if images:
        result["_vision_images"] = images
        result["_vision_caption"] = pptx_verify_caption(
            structure, total_slides=total_slides, preview_slides=len(images)
        )
    else:
        result["visual_review"] = (
            "Rendered slides are not available to inspect; rely on the structural "
            "report. Every slide must carry real, specific content — no empty slides "
            "or leftover placeholders — before delivering."
        )
    return result


def scan_docx_structure(docx_bytes: bytes) -> dict[str, Any]:
    """Count paragraphs/tables and flag leftover-template signals."""
    import docx

    try:
        document = docx.Document(BytesIO(docx_bytes))
    except Exception as exc:  # noqa: BLE001 - report instead of crashing the tool
        return {"error": f"could not open document for inspection: {exc}"}

    paragraphs = [p.text for p in document.paragraphs]
    non_empty_paragraphs = [t for t in paragraphs if t.strip()]

    placeholder_hits: list[str] = []
    empty_cells = 0
    total_cells = 0
    table_count = 0

    for text in paragraphs:
        collect_placeholders(text, placeholder_hits)

    for table in document.tables:
        table_count += 1
        for row in table.rows:
            for cell in row.cells:
                total_cells += 1
                cell_text = cell.text.strip()
                collect_placeholders(cell_text, placeholder_hits)
                if cell_text.lower() in EMPTY_CELL_VALUES:
                    empty_cells += 1

    # Rough page estimate: word-processor pages run ~3 paragraphs/inch of
    # body plus tables. This is only a hint; the renderer's page count is
    # authoritative when available.
    page_estimate = max(1, (len(non_empty_paragraphs) + table_count * 4) // 35)
    mostly_empty_cells = bool(total_cells) and empty_cells / total_cells > 0.5
    repeated, repeated_example = _repeated_paragraphs(non_empty_paragraphs)

    return {
        "paragraph_count": len(paragraphs),
        "non_empty_paragraphs": len(non_empty_paragraphs),
        "table_count": table_count,
        "table_cells": total_cells,
        "empty_or_dash_cells": empty_cells,
        "leftover_placeholders": len(placeholder_hits),
        "placeholder_examples": placeholder_hits[:10],
        "page_estimate": page_estimate,
        "looks_unfilled": bool(placeholder_hits) or mostly_empty_cells,
        # Padding signal: copies of the same substantive paragraph beyond
        # its first occurrence. A live agent inflated a memo with ten
        # copies of one sentence to fake a length target.
        "repeated_paragraphs": repeated,
        **(
            {"repeated_paragraph_example": repeated_example}
            if repeated_example
            else {}
        ),
    }


def _repeated_paragraphs(paragraphs: list[str]) -> tuple[int, str | None]:
    """Duplicate count and an example of the most-repeated long paragraph."""
    counts: dict[str, int] = {}
    originals: dict[str, str] = {}
    for text in paragraphs:
        normalized = " ".join(text.split()).lower()
        if len(normalized) < REPEAT_MIN_CHARS:
            continue
        counts[normalized] = counts.get(normalized, 0) + 1
        originals.setdefault(normalized, text.strip())
    duplicates = sum(n - 1 for n in counts.values() if n > 1)
    if not duplicates:
        return 0, None
    worst = max(counts, key=lambda key: counts[key])
    return duplicates, originals[worst][:80]


#: Formats the UNO sidecar can convert a document into.
_CONVERT_FORMATS = ("pdf", "html", "txt", "odt", "docx")


def convert_document(workdir: Path, relative: str, to_format: str) -> dict[str, Any]:
    """Convert a session document to another format via the UNO sidecar.

    Writes the result under ``outputs/`` and returns its session-relative
    path. Conversion runs server-side (the sandbox cannot reach UNO).
    """
    import backend.core.wopi.uno_client as uno_client
    fmt = (to_format or "").strip().lower()
    if fmt not in _CONVERT_FORMATS:
        return {
            "error": (
                f"unsupported to_format {to_format!r}; supported: "
                + ", ".join(_CONVERT_FORMATS)
                + " (markdown export is not available through this path)"
            )
        }
    try:
        source_path = resolve_session_file(workdir, relative)
    except ValueError as exc:
        return {"error": str(exc)}
    try:
        data = read_bounded_file(source_path, max_bytes=MAX_DELIVER_BYTES)
    except SessionFileReadError as exc:
        return {"error": str(exc)}
    if not data:
        return {"error": f"{relative!r} is empty; nothing to convert."}

    try:
        converted = uno_client.convert(
            data, to_format=fmt, from_format=source_path.suffix.lstrip(".")
        )
    except uno_client.UnoSidecarUnavailable as exc:
        return {"error": f"document converter unavailable: {exc}"}
    except Exception as exc:  # noqa: BLE001 - surface conversion errors to the agent
        logger.warning("convert_document failed (%s -> %s): %s", relative, fmt, exc)
        return {"error": f"conversion to {fmt} failed: {exc}"}

    out_dir = workdir / "outputs"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{source_path.stem}.{fmt}"
    out_path.write_bytes(converted)
    return {
        "render_hint": "deliverable_convert",
        "ok": True,
        "from": relative,
        "to_format": fmt,
        "output_path": str(out_path.relative_to(workdir)),
        "size_bytes": len(converted),
    }


def render_docx_page_images(
    docx_bytes: bytes,
) -> tuple[list[str], int, str | None]:
    """docx -> PDF (UNO) -> leading page PNGs as ``data:`` URLs.

    Returns ``(images, total_pages, note)``; images cover the first
    ``_MAX_PREVIEW_PAGES`` of ``total_pages``. See ``_render_via_libreoffice``.
    """
    return _render_via_libreoffice(
        docx_bytes, source_format="docx", dpi=_RENDER_DPI, max_pages=_MAX_PREVIEW_PAGES
    )


def render_pptx_page_images(
    pptx_bytes: bytes,
) -> tuple[list[str], int, str | None]:
    """pptx -> PDF (UNO) -> contact sheet + leading slides as data URLs.

    LibreOffice Impress renders one PDF page per slide, so ``total_pages`` is
    the deck's slide count. When the deck is longer than the leading-slide
    budget, the first image is an all-slide contact sheet so a visual pass can
    inspect the whole deck, not just the opening slides.
    """
    if _MAX_PREVIEW_SLIDES <= 1:
        return _render_via_libreoffice(
            pptx_bytes,
            source_format="pptx",
            dpi=_RENDER_DPI,
            max_pages=_MAX_PREVIEW_SLIDES,
        )
    rendered = _render_pptx_contact_sheet_and_previews(pptx_bytes)
    if rendered is not None:
        return rendered
    return _render_via_libreoffice(
        pptx_bytes, source_format="pptx", dpi=_RENDER_DPI, max_pages=_MAX_PREVIEW_SLIDES
    )


def _render_pptx_contact_sheet_and_previews(
    pptx_bytes: bytes,
) -> tuple[list[str], int, str | None] | None:
    """Render every slide into one overview image plus leading detail slides."""
    import backend.core.wopi.uno_client as uno_client

    try:
        pdf_bytes = uno_client.convert(pptx_bytes, to_format="pdf", from_format="pptx")
    except uno_client.UnoSidecarUnavailable as exc:
        return [], 0, f"document renderer unavailable: {exc}"
    except Exception as exc:  # noqa: BLE001 - fall back to the existing renderer
        logger.warning("verify_document: pptx->pdf conversion failed: %s", exc)
        return [], 0, f"could not render presentation to PDF: {exc}"

    from backend.core.wopi.pdf_preview import (
        PdfRasterizeError,
        PdfRasterizeUnavailable,
        pdf_page_count,
        rasterize_pdf_pages,
    )

    try:
        total_pages = pdf_page_count(pdf_bytes)
    except (PdfRasterizeUnavailable, PdfRasterizeError) as exc:
        logger.warning("verify_document: pptx pdfinfo page count failed: %s", exc)
        return None
    if total_pages <= _MAX_PREVIEW_SLIDES:
        try:
            images = rasterize_pdf_pages(
                pdf_bytes, dpi=_RENDER_DPI, max_pages=_MAX_PREVIEW_SLIDES
            )
        except PdfRasterizeUnavailable as exc:
            return [], 0, str(exc)
        except PdfRasterizeError as exc:
            logger.warning("verify_document: pptx rasterization failed: %s", exc)
            return [], 0, f"could not rasterize presentation slides: {exc}"
        return images, max(total_pages, len(images)), None

    try:
        from pdf2image import convert_from_bytes
    except Exception:  # noqa: BLE001 - import availability check
        return [], 0, "page rasterizer (poppler/pdf2image) is not installed"
    try:
        pages = convert_from_bytes(
            pdf_bytes,
            dpi=_PPTX_CONTACT_SHEET_DPI,
            first_page=1,
            last_page=total_pages,
            fmt="png",
        )
    except Exception as exc:  # noqa: BLE001 - poppler failures are opaque
        logger.warning("verify_document: pptx contact sheet rasterization failed: %s", exc)
        return [], 0, f"could not rasterize presentation slides: {exc}"
    if not pages:
        return [], 0, "could not rasterize presentation slides: no images returned"

    contact_sheet = _pptx_contact_sheet_data_url(pages)
    detail_count = max(0, _MAX_PREVIEW_SLIDES - 1)
    try:
        detail_images = rasterize_pdf_pages(pdf_bytes, dpi=_RENDER_DPI, max_pages=detail_count)
    except (PdfRasterizeUnavailable, PdfRasterizeError) as exc:
        logger.warning("verify_document: pptx detail rasterization failed: %s", exc)
        detail_images = []
    return [contact_sheet, *detail_images], total_pages, None


def _pptx_contact_sheet_data_url(pages: list[Any]) -> str:
    from PIL import Image, ImageDraw

    thumbs: list[Image.Image] = []
    thumb_w, thumb_h = _PPTX_CONTACT_THUMBNAIL
    label_h = 24
    padding = 16
    cell_w = thumb_w + padding * 2
    cell_h = thumb_h + label_h + padding * 2
    for index, page in enumerate(pages, start=1):
        thumb = page.convert("RGB")
        thumb.thumbnail((thumb_w, thumb_h))
        cell = Image.new("RGB", (cell_w, cell_h), (246, 245, 240))
        cell.paste(thumb, ((cell_w - thumb.width) // 2, padding))
        draw = ImageDraw.Draw(cell)
        draw.text((padding, padding + thumb_h + 4), f"slide {index:02d}", fill=(25, 25, 21))
        thumbs.append(cell)

    columns = min(_PPTX_CONTACT_COLUMNS, max(1, len(thumbs)))
    rows = (len(thumbs) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * cell_w, rows * cell_h), (232, 231, 225))
    for idx, thumb in enumerate(thumbs):
        sheet.paste(thumb, ((idx % columns) * cell_w, (idx // columns) * cell_h))
    buffer = BytesIO()
    sheet.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def _render_via_libreoffice(
    data: bytes, *, source_format: str, dpi: int, max_pages: int
) -> tuple[list[str], int, str | None]:
    """Office document bytes -> PDF (UNO) -> leading page PNGs as ``data:`` URLs.

    Returns ``(images, total_pages, note)``. ``total_pages`` is the full
    rendered length — images cover only the first ``max_pages`` of it.
    ``note`` is set (and ``images`` empty, ``total_pages`` 0) when rendering is
    unavailable, so the caller can degrade to a structural-only report instead
    of failing the verification. The source format is auto-detected by UNO.
    """
    import backend.core.wopi.uno_client as uno_client

    try:
        pdf_bytes = uno_client.convert(data, to_format="pdf", from_format=source_format)
    except uno_client.UnoSidecarUnavailable as exc:
        return [], 0, f"document renderer unavailable: {exc}"
    except Exception as exc:  # noqa: BLE001 - never fail verification on render error
        logger.warning("verify_document: office->pdf conversion failed: %s", exc)
        return [], 0, f"could not render document to PDF: {exc}"

    from backend.core.wopi.pdf_preview import (
        PdfRasterizeError,
        PdfRasterizeUnavailable,
        pdf_page_count,
        rasterize_pdf_pages,
    )

    try:
        images = rasterize_pdf_pages(pdf_bytes, dpi=dpi, max_pages=max_pages)
    except PdfRasterizeUnavailable as exc:
        return [], 0, str(exc)
    except PdfRasterizeError as exc:
        logger.warning("verify_document: PDF rasterization failed: %s", exc)
        return [], 0, f"could not rasterize PDF pages: {exc}"
    try:
        total_pages = pdf_page_count(pdf_bytes)
    except (PdfRasterizeUnavailable, PdfRasterizeError) as exc:
        # The previews rendered, so the PDF is sound; a pdfinfo failure
        # degrades the count to "at least the previews" rather than
        # discarding a successful verification.
        logger.warning("verify_document: pdfinfo page count failed: %s", exc)
        total_pages = len(images)
    return images, max(total_pages, len(images)), None


def _verify_caption(
    structure: dict[str, Any], *, total_pages: int, preview_pages: int
) -> str:
    leftover = structure.get("leftover_placeholders", 0)
    empty_cells = structure.get("empty_or_dash_cells", 0)
    repeated = structure.get("repeated_paragraphs", 0)
    flags: list[str] = []
    if leftover:
        flags.append(f"{leftover} leftover placeholder(s)")
    if empty_cells:
        flags.append(f"{empty_cells} empty/dash table cell(s)")
    if repeated:
        flags.append(
            f"{repeated} duplicated paragraph(s) — repeating content to "
            "inflate length is padding; replace with substantive material "
            "or remove"
        )
    status = (
        "Structural scan flags: " + ", ".join(flags) + "."
        if flags
        else "Structural scan found no leftover placeholders."
    )
    rendered = (
        f"The document renders as {total_pages} page(s); showing the first "
        f"{preview_pages} for visual verification. "
        if total_pages > preview_pages
        else f"Rendered all {total_pages} page(s) of the document for visual verification. "
    )
    return rendered + (
        f"{status} Inspect every page: confirm each section, table, and cover field is "
        "filled with real content (watch the cover page text boxes, which the structural "
        "scan can miss), layout is clean (no clipping, overlap, or empty cells), and the "
        "document reads as complete. If anything is wrong, fix the source in run_python "
        "and verify again before delivering."
    )
