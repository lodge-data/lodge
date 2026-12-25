"""Render any session file to page images so the agent can *see* it.

``verify_document`` covers the write path: the agent renders the
``.docx``/``.pptx`` it just authored and inspects its own output. This
module covers the read path, which had no equivalent — a PDF, image, or
Office file staged into ``inputs/`` from a chat attachment was opaque
bytes the agent could only extract *text* from.

That gap produced wrong work, not just missing work. Asked to recreate an
attached PDF "looking the same", the agent could parse its words but never
look at it, and (under a prompt telling it to verify visually) narrated a
comparison it was structurally incapable of making. Reading a source is
now the same kind of operation as reading a deliverable: render it, look
at the pages.

PDFs rasterize directly; Office formats go through the LibreOffice UNO
sidecar to PDF first (server-side — the sandbox has no network); images
pass through downscaled. Pages ride back under ``_vision_images`` for the
agent loop to turn into image content blocks, exactly as verify does.
"""

from __future__ import annotations

import base64
import logging
from io import BytesIO
from pathlib import Path
from typing import Any

from backend.core.agent.loop.vision import MAX_VISION_IMAGES
from backend.core.agent.run_python.bounded_file import SessionFileReadError, read_bounded_file

logger = logging.getLogger(__name__)

# Bound to the loop's cap rather than restated: it silently drops images
# beyond MAX_VISION_IMAGES, so rendering more would burn render time on
# pages no model ever sees, and a copy of the number would drift the day
# the cap moves. Longer sources are paged through via ``from_page``.
_MAX_INSPECT_PAGES = MAX_VISION_IMAGES
_RENDER_DPI = 110
# Long-edge cap for a pass-through image. Full-resolution photos cost
# vision tokens without adding legibility at the model's input scale.
_IMAGE_MAX_EDGE = 1400

# Decode budgets. Both formats let a tiny file declare an enormous raster,
# and the decode happens in the API process:
#
# - PIL only *warns* between 89.5M and 179M pixels (Image.MAX_IMAGE_PIXELS
#   and 2x it), so a 107KB uniform PNG at 12000x8000 decodes to a ~500MB
#   resident buffer and returns success.
# - A PDF MediaBox may legally be 14400pt (200in) square. At 110 DPI that
#   is 484M pixels per page, so a 435-byte PDF can ask for gigabytes
#   across one render window.
#
# Neither is malformed input a parser would reject, so the bound has to be
# ours. Both budgets are checked from header/metadata BEFORE any decode.
# 40M pixels is roughly A3 at 600 DPI — far past anything that stays
# legible once it is scaled into the model's input window.
_MAX_IMAGE_PIXELS = 40_000_000
_MAX_RENDER_PIXELS_PER_PAGE = 40_000_000

_PDF_SUFFIXES = frozenset({".pdf"})
_OFFICE_SUFFIXES = frozenset(
    {
        ".docx",
        ".doc",
        ".odt",
        ".rtf",
        ".pptx",
        ".ppt",
        ".odp",
        ".xlsx",
        ".xls",
        ".ods",
    }
)
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"})

# Public so callers that hint at inspectability (the shell runtime points
# at renderable staged inputs) don't re-list the formats.
RENDERABLE_SUFFIXES = _PDF_SUFFIXES | _OFFICE_SUFFIXES | _IMAGE_SUFFIXES
_SUPPORTED = sorted(RENDERABLE_SUFFIXES)


def inspect_file(workdir: Path, relative: str, *, from_page: int = 1) -> dict[str, Any]:
    """Render a session file to page images for visual inspection. Tool result."""
    from backend.core.agent.run_python.session_executor import (
        MAX_DELIVER_BYTES,
        resolve_session_file,
    )

    try:
        source_path = resolve_session_file(workdir, relative)
    except ValueError as exc:
        return {"error": str(exc)}

    suffix = source_path.suffix.lower()
    if suffix not in RENDERABLE_SUFFIXES:
        return {
            "error": (
                f"inspect_file cannot render {source_path.suffix!r}. Supported: "
                + ", ".join(_SUPPORTED)
                + ". Plain-text formats (.txt, .csv, .json, .md) carry no layout "
                "to look at — read them with action=run instead."
            )
        }

    try:
        data = read_bounded_file(source_path, max_bytes=MAX_DELIVER_BYTES)
    except SessionFileReadError as exc:
        return {"error": str(exc)}
    if not data:
        return {"error": f"{relative!r} is empty; there is nothing to inspect."}

    start = max(1, int(from_page or 1))

    if suffix in _IMAGE_SUFFIXES:
        return inspect_image_bytes(relative, data)
    if suffix in _PDF_SUFFIXES:
        return _inspect_pdf(relative, data, start=start, kind="pdf")
    return _inspect_office(relative, data, suffix=suffix, start=start)


def _inspect_office(relative: str, data: bytes, *, suffix: str, start: int) -> dict[str, Any]:
    """Office bytes -> PDF (UNO sidecar) -> page images."""
    import backend.core.wopi.uno_client as uno_client

    try:
        pdf_bytes = uno_client.convert(data, to_format="pdf", from_format=suffix.lstrip("."))
    except uno_client.UnoSidecarUnavailable as exc:
        return {"error": f"document renderer unavailable: {exc}"}
    except Exception as exc:  # noqa: BLE001 - surface conversion failure to the agent
        logger.warning("inspect_file: office->pdf conversion failed (%s): %s", relative, exc)
        return {"error": f"could not render {relative!r} for inspection: {exc}"}
    return _inspect_pdf(relative, pdf_bytes, start=start, kind="office")


def _inspect_pdf(relative: str, pdf_bytes: bytes, *, start: int, kind: str) -> dict[str, Any]:
    from backend.core.wopi.pdf_preview import (
        PdfRasterizeError,
        PdfRasterizeUnavailable,
        pdf_page_count,
        rasterize_pdf_pages,
    )

    try:
        total_pages = pdf_page_count(pdf_bytes)
    except (PdfRasterizeUnavailable, PdfRasterizeError) as exc:
        # The count is advisory; a failure here must not block the render,
        # so fall back to "at least what we rasterize" below.
        logger.warning("inspect_file: page count failed (%s): %s", relative, exc)
        total_pages = 0

    if total_pages and start > total_pages:
        return {
            "error": (f"{relative!r} has {total_pages} page(s); from_page={start} is past the end.")
        }

    dpi = _safe_render_dpi(pdf_bytes, start=start, count=_MAX_INSPECT_PAGES)
    try:
        images = rasterize_pdf_pages(
            pdf_bytes,
            dpi=dpi,
            max_pages=_MAX_INSPECT_PAGES,
            first_page=start,
        )
    except PdfRasterizeUnavailable as exc:
        return {"error": str(exc)}
    except PdfRasterizeError as exc:
        logger.warning("inspect_file: rasterization failed (%s): %s", relative, exc)
        return {"error": f"could not rasterize {relative!r}: {exc}"}

    if not images:
        return {"error": f"could not rasterize any page of {relative!r}."}

    last_shown = start + len(images) - 1
    # A pdfinfo failure left the count at 0; the pages we actually rendered
    # are then the only floor we have.
    total_pages = max(total_pages, last_shown)
    result: dict[str, Any] = {
        "render_hint": "source_inspect",
        "ok": True,
        "path": relative,
        "kind": kind,
        "total_pages": total_pages,
        "pages_shown": [start, last_shown],
        "_vision_images": images,
        "_vision_caption": _page_caption(relative, start=start, last=last_shown, total=total_pages),
    }
    if dpi < _RENDER_DPI:
        # Say it rather than quietly hand back a soft render: the agent is
        # about to judge fine layout detail from these pages.
        result["render_note"] = (
            f"Rendered at {dpi} DPI instead of {_RENDER_DPI} because the page "
            "is unusually large; fine detail may be soft."
        )
    if last_shown < total_pages:
        result["more_pages"] = (
            f"Pages {last_shown + 1}-{total_pages} are not shown. Call inspect_file "
            f"again with from_page={last_shown + 1} to see them."
        )
    return result


def _safe_render_dpi(pdf_bytes: bytes, *, start: int, count: int) -> int:
    """Render DPI clamped so no page in the window blows the pixel budget.

    Page geometry comes from the page tree via ``pypdf`` (metadata only, no
    rasterizing), so an oversized MediaBox is caught before poppler is asked
    to allocate for it. Unreadable geometry falls back to the default DPI —
    poppler is the one that would reject the file, and refusing to render
    here would turn every quirky-but-fine PDF into an inspection failure.
    """
    try:
        from pypdf import PdfReader

        reader = PdfReader(BytesIO(pdf_bytes))
        window = reader.pages[start - 1 : start - 1 + count]
        largest = max(
            (abs(float(page.mediabox.width) * float(page.mediabox.height)) for page in window),
            default=0.0,
        )
    except Exception as exc:  # noqa: BLE001 - geometry is advisory, not a gate
        logger.warning("inspect_file: could not read page geometry: %s", exc)
        return _RENDER_DPI
    if largest <= 0:
        return _RENDER_DPI
    # pixels = (w/72 * dpi) * (h/72 * dpi), so the budget bounds dpi at
    # 72 * sqrt(budget / area_in_points).
    ceiling = 72.0 * (_MAX_RENDER_PIXELS_PER_PAGE / largest) ** 0.5
    # Never drop below 1 DPI, which poppler rejects outright.
    return max(1, min(_RENDER_DPI, int(ceiling)))


def inspect_image_bytes(relative: str, data: bytes) -> dict[str, Any]:
    """Pass an image through as a data URL, downscaled to the vision budget."""
    from PIL import Image

    try:
        image = Image.open(BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - malformed uploads are the agent's to report
        return {"error": f"could not open {relative!r} as an image: {exc}"}

    # Image.open parses the header without decoding pixels, so the size is
    # known before anything is allocated. Bound it here: PIL's own guard
    # only warns through most of the dangerous range.
    original_size = image.size
    pixels = original_size[0] * original_size[1]
    if pixels > _MAX_IMAGE_PIXELS:
        return {
            "error": (
                f"{relative!r} is {original_size[0]}x{original_size[1]} "
                f"({pixels / 1_000_000:.0f} megapixels), past the "
                f"{_MAX_IMAGE_PIXELS // 1_000_000} megapixel inspection limit. "
                "Downscale it with PIL in action=run and inspect the smaller "
                "copy."
            )
        }

    try:
        image.load()
    except Exception as exc:  # noqa: BLE001 - truncated or corrupt pixel data
        return {"error": f"could not decode {relative!r} as an image: {exc}"}
    # Flatten alpha onto white: a transparent PNG otherwise renders as
    # black-on-black once encoded, which reads as a broken source image.
    # Bound to a new name — Image.open returns an ImageFile, and convert()
    # returns a plain Image, so reusing the variable is a type error.
    rendered: Image.Image
    if image.mode in ("RGBA", "LA", "P"):
        with_alpha = image.convert("RGBA")
        rendered = Image.new("RGB", with_alpha.size, (255, 255, 255))
        rendered.paste(with_alpha, mask=with_alpha.split()[-1])
    elif image.mode != "RGB":
        rendered = image.convert("RGB")
    else:
        rendered = image

    if max(rendered.size) > _IMAGE_MAX_EDGE:
        rendered.thumbnail((_IMAGE_MAX_EDGE, _IMAGE_MAX_EDGE))

    buffer = BytesIO()
    try:
        rendered.save(buffer, format="PNG")
    except Exception as exc:  # noqa: BLE001 - encoder failure, report don't crash
        return {"error": f"could not encode {relative!r} for inspection: {exc}"}
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")

    return {
        "render_hint": "source_inspect",
        "ok": True,
        "path": relative,
        "kind": "image",
        "total_pages": 1,
        "pages_shown": [1, 1],
        "pixel_size": list(original_size),
        "_vision_images": [f"data:image/png;base64,{encoded}"],
        "_vision_caption": (
            f"{relative} — the actual image. Describe what you see before "
            "acting on it, and never assert anything about its appearance "
            "that you cannot see here."
        ),
    }


def _page_caption(relative: str, *, start: int, last: int, total: int) -> str:
    span = f"page {start}" if start == last else f"pages {start}-{last}"
    scope = (
        f"Showing {span} of {total}."
        if (start, last) != (1, total)
        else f"Showing all {total} page(s)."
    )
    return (
        f"{relative} rendered for visual inspection. {scope} This is what the file "
        "actually looks like. Read the layout, not just the words: page geometry and "
        "margins, the title/cover treatment, typeface and weight, colors and rules, "
        "how headings and tables are styled, spacing, and anything repeated in the "
        "header or footer. If you are recreating or matching this file, work from "
        "what you see here, render your own version, and compare them page by page. "
        "Never claim two documents look alike unless you have looked at both."
    )


__all__ = ["RENDERABLE_SUFFIXES", "inspect_file", "inspect_image_bytes"]
