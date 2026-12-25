"""Structural scan + visual-review caption for PowerPoint (.pptx) deliverable
verification.

The render half (pptx -> PDF -> per-slide images) lives in ``verify`` next to
the docx renderer, since both share the LibreOffice pipeline. This module is
the slide-structure analogue of ``scan_docx_structure`` / ``_verify_caption``:
it opens the deck with python-pptx, counts slides, and flags the same
leftover-template and padding signals the docx scan does.
"""

from __future__ import annotations

from io import BytesIO
from typing import Any

from backend.core.agent.run_python.verify_signals import (
    REPEAT_MIN_CHARS,
    collect_placeholders,
)


def scan_pptx_structure(pptx_bytes: bytes) -> dict[str, Any]:
    """Count slides and flag empty slides / leftover-template signals."""
    from pptx import Presentation

    try:
        presentation = Presentation(BytesIO(pptx_bytes))
    except Exception as exc:  # noqa: BLE001 - report instead of crashing the tool
        return {"error": f"could not open presentation for inspection: {exc}"}

    placeholder_hits: list[str] = []
    slide_count = 0
    empty_slides = 0
    slides_without_title = 0
    total_words = 0
    slide_bodies: list[str] = []

    for slide in presentation.slides:
        slide_count += 1
        title_shape = slide.shapes.title
        title_text = (
            title_shape.text_frame.text.strip()
            if title_shape is not None and title_shape.has_text_frame
            else ""
        )
        parts: list[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame and shape.text_frame.text.strip():
                parts.append(shape.text_frame.text)
            if shape.has_table:
                for row in shape.table.rows:
                    for cell in row.cells:
                        if cell.text.strip():
                            parts.append(cell.text)
        joined = "\n".join(parts)
        collect_placeholders(joined, placeholder_hits)
        total_words += len(joined.split())
        if not joined.strip():
            empty_slides += 1
        if not title_text:
            slides_without_title += 1
        body_only = joined.replace(title_text, "", 1) if title_text else joined
        slide_bodies.append(" ".join(body_only.split()).lower())

    repeated_slides, repeated_example = _repeated_slides(slide_bodies)
    return {
        "slide_count": slide_count,
        "empty_slides": empty_slides,
        "slides_without_title": slides_without_title,
        "total_words": total_words,
        "words_per_slide": round(total_words / slide_count, 1) if slide_count else 0,
        "leftover_placeholders": len(placeholder_hits),
        "placeholder_examples": placeholder_hits[:10],
        "looks_unfilled": bool(placeholder_hits) or empty_slides > 0,
        # Padding signal: whole slides whose body text is duplicated.
        "repeated_slides": repeated_slides,
        **({"repeated_slide_example": repeated_example} if repeated_example else {}),
    }


def _repeated_slides(slide_bodies: list[str]) -> tuple[int, str | None]:
    """Duplicate count + example of the most-repeated substantive slide body."""
    counts: dict[str, int] = {}
    for body in slide_bodies:
        if len(body) < REPEAT_MIN_CHARS:
            continue
        counts[body] = counts.get(body, 0) + 1
    duplicates = sum(n - 1 for n in counts.values() if n > 1)
    if not duplicates:
        return 0, None
    worst = max(counts, key=lambda key: counts[key])
    return duplicates, worst[:80]


def pptx_verify_caption(
    structure: dict[str, Any], *, total_slides: int, preview_slides: int
) -> str:
    """Vision caption telling the model how to read the rendered slides."""
    empty = structure.get("empty_slides", 0)
    leftover = structure.get("leftover_placeholders", 0)
    no_title = structure.get("slides_without_title", 0)
    repeated = structure.get("repeated_slides", 0)
    flags: list[str] = []
    if empty:
        flags.append(f"{empty} empty slide(s)")
    if leftover:
        flags.append(f"{leftover} leftover placeholder(s)")
    if no_title:
        flags.append(f"{no_title} slide(s) without a title")
    if repeated:
        flags.append(
            f"{repeated} duplicated slide(s) — repeating a slide to pad the count "
            "is not content; replace with substantive material or cut it"
        )
    status = (
        "Structural scan flags: " + ", ".join(flags) + "."
        if flags
        else "Structural scan found no empty slides or leftover placeholders."
    )
    rendered = (
        f"The deck renders as {total_slides} slide(s); showing an all-slide "
        f"contact sheet plus {max(0, preview_slides - 1)} leading full-size "
        "slide preview(s) for visual verification. "
        if total_slides > preview_slides
        else f"Rendered all {total_slides} slide(s) for visual verification. "
    )
    return rendered + (
        f"{status} Inspect every slide: confirm each has a clear title and real, "
        "specific content, that text fits inside the slide (no overflow past the edge "
        "or shapes overlapping), tables and charts are legible, and the visual style is "
        "consistent. If anything is wrong, fix the source in run_python and verify "
        "again before delivering."
    )
