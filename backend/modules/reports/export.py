"""Render :class:`Report` rows to PDF + DOCX bytes.

Two pure functions — ``render_pdf`` and ``render_docx`` — each
accept a :class:`Report` and an ``asset_label_lookup`` mapping
``(kind, id) -> display name``. The lookup is resolved at the
endpoint layer so this module stays free of DB concerns and the
renderers are trivially testable with a fixture dict.

Unicode handling:

- **DOCX** — python-docx writes UTF-8 natively. All characters
  render correctly regardless of script.
- **PDF** — reportlab's Helvetica is Latin-1 only. We render the
  body by first trying to register a Unicode TTF (DejaVuSans) from
  any of the common system paths. If found, Unicode works
  end-to-end. If not, we fall back to Latin-1 plus per-character
  replacement (U+FFFD → '?') so the export never 500s on a
  non-Latin paste, it just renders those runs as '?'. Both paths
  are exercised in tests.

Markdown rendering is intentionally minimal: ATX headers
(``#``..``####``), blank-line paragraph breaks, and `-`-prefixed
bullet lists. Rich rendering (tables, blockquotes, code blocks,
inline HTML) is intentionally out of scope — a research narrative's
load-bearing structure is headings and paragraphs.
"""

from __future__ import annotations

import io
import logging
import os
import threading
from html import escape as _html_escape
from typing import Optional

from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFError, TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from backend.models.documents.reports import Report
from backend.modules.reports.export_docx import render_docx
from backend.modules.reports.export_labels import (
    AssetLabelLookup,
    build_asset_label_lookup,
)
from backend.modules.reports.export_labels import (
    ref_line as _ref_line,
)
from backend.modules.reports.export_markdown import (
    Block as _Block,
)
from backend.modules.reports.export_markdown import (
    apply_inline_markup as _apply_inline_markup,
)
from backend.modules.reports.export_markdown import (
    parse_markdown as _parse_markdown,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Markdown → block stream
# ---------------------------------------------------------------------------
#
# Block-level rules:
#   ``# .. ####``      → heading (level 1..4)
#   ``- x`` / ``* x``  → bullet
#   ``1. x``           → numbered list item (counter resets on a blank line)
#   ``> x``            → blockquote
#   blank line         → paragraph break
#
# Inline rules (applied AFTER xml-escape inside ``markdown_to_pdf``):
#   ``**x**`` / ``__x__``  → bold via reportlab ``<b>`` tag
#   ``*x*`` / ``_x_``      → italic via ``<i>`` tag
#   `` `x` ``              → monospace via ``<font face="Courier">`` tag
#   ``[x](url)``           → external link via reportlab ``<link>`` tag
#
# All inline rules deliberately use reportlab's intrinsic markup tags
# (which run AFTER xml-escape), so a literal ``&`` in the source still
# renders as ``&amp;`` and a markup-shaped author name like
# ``<font color="red">`` still renders as plaintext rather than as
# operator-controlled markup.


# ---------------------------------------------------------------------------
# PDF renderer (reportlab)
# ---------------------------------------------------------------------------

# Search path for a Unicode TTF. First hit wins; in Docker we land on
# the Debian DejaVu path, on macOS dev we land on Helvetica (falls
# back to Latin-1-safe mode).
_UNICODE_FONT_PATHS: tuple[str, ...] = (
    # Debian / Ubuntu
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed.ttf",
    # Alpine
    "/usr/share/fonts/ttf-dejavu/DejaVuSans.ttf",
    # Fedora / RHEL
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    # macOS
    "/Library/Fonts/Arial Unicode.ttf",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
)

_UNICODE_FONT_NAME = "LodgeUnicode"
_UNICODE_FONT_READY: Optional[bool] = None
# Serializes the first-call registration. Without this, two
# concurrent export requests can both enter the registration block
# and the second call to ``registerFont`` raises a TTFError that
# (a) is caught and suppressed and (b) flips the cached flag back
# to False — permanently disabling Unicode for all subsequent
# requests in the process. The lock costs nothing on the warm path
# (we read the cached bool before acquiring) and is held for under
# a millisecond on the cold path.
_UNICODE_FONT_LOCK = threading.Lock()


def _ensure_unicode_font() -> bool:
    """Register a Unicode TTF with reportlab on first call.

    Returns True iff the font is available. Memoized because
    registering the same font twice raises in reportlab. A False
    result is cached too so we don't keep statting the filesystem
    on every export.
    """
    global _UNICODE_FONT_READY
    if _UNICODE_FONT_READY is not None:
        return _UNICODE_FONT_READY
    with _UNICODE_FONT_LOCK:
        # Re-check inside the lock — another thread may have
        # populated the cache while we were waiting.
        if _UNICODE_FONT_READY is not None:
            return _UNICODE_FONT_READY
        for path in _UNICODE_FONT_PATHS:
            if not os.path.isfile(path):
                continue
            try:
                pdfmetrics.registerFont(TTFont(_UNICODE_FONT_NAME, path))
            except TTFError as exc:
                logger.warning("Unicode font at %s failed to register: %s", path, exc)
                continue
            _UNICODE_FONT_READY = True
            logger.info("Registered Unicode PDF font from %s", path)
            return True
        _UNICODE_FONT_READY = False
        logger.info(
            "No Unicode TTF found on system; PDF export will Latin-1-safe-encode "
            "non-ASCII characters. DOCX export preserves full Unicode."
        )
        return False


def _safe_latin1(text: str) -> str:
    """Replace non-Latin-1 code points with '?' so reportlab's
    Helvetica never raises. A no-op for ASCII / Latin-1 text."""
    return text.encode("latin-1", errors="replace").decode("latin-1")


def _pdf_styles(font_name: str) -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    styles: dict[str, ParagraphStyle] = {
        "title": ParagraphStyle(
            "Title",
            parent=base["Title"],
            fontName=font_name,
            fontSize=18,
            leading=22,
            spaceAfter=12,
        ),
        "h1": ParagraphStyle(
            "H1",
            parent=base["Heading1"],
            fontName=font_name,
            fontSize=14,
            leading=18,
            spaceBefore=12,
            spaceAfter=6,
        ),
        "h2": ParagraphStyle(
            "H2",
            parent=base["Heading2"],
            fontName=font_name,
            fontSize=12,
            leading=15,
            spaceBefore=10,
            spaceAfter=4,
        ),
        "h3": ParagraphStyle(
            "H3",
            parent=base["Heading3"],
            fontName=font_name,
            fontSize=11,
            leading=14,
            spaceBefore=8,
            spaceAfter=3,
        ),
        "h4": ParagraphStyle(
            "H4",
            parent=base["Heading4"],
            fontName=font_name,
            fontSize=10,
            leading=13,
            spaceBefore=6,
            spaceAfter=2,
        ),
        "body": ParagraphStyle(
            "Body",
            parent=base["BodyText"],
            fontName=font_name,
            fontSize=10,
            leading=14,
            spaceAfter=6,
        ),
        "bullet": ParagraphStyle(
            "Bullet",
            parent=base["BodyText"],
            fontName=font_name,
            fontSize=10,
            leading=14,
            leftIndent=18,
            bulletIndent=6,
            spaceAfter=2,
        ),
        "numbered": ParagraphStyle(
            "Numbered",
            parent=base["BodyText"],
            fontName=font_name,
            fontSize=10,
            leading=14,
            leftIndent=22,
            bulletIndent=6,
            spaceAfter=2,
        ),
        "quote": ParagraphStyle(
            "Quote",
            parent=base["BodyText"],
            fontName=font_name,
            fontSize=10,
            leading=14,
            leftIndent=20,
            rightIndent=20,
            textColor="#525252",
            spaceBefore=4,
            spaceAfter=6,
        ),
        "refs_header": ParagraphStyle(
            "RefsHeader",
            parent=base["Heading2"],
            fontName=font_name,
            fontSize=12,
            leading=15,
            spaceBefore=18,
            spaceAfter=6,
        ),
    }
    return styles


def _make_pdf_encoder(have_unicode: bool):
    """Return an ``encode(text) -> safe_xml`` callable that:
    1. Latin-1 substitutes when no Unicode font is available
    2. XML-escapes the input
    3. Applies inline markdown markup → reportlab tags

    Returned as a closure so both ``markdown_to_pdf`` and
    ``render_pdf`` get the same encoding pipeline without a free
    function and without copy-paste."""

    def encode(text: str) -> str:
        encoded = text if have_unicode else _safe_latin1(text)
        return _apply_inline_markup(_html_escape(encoded, quote=False))

    return encode


def _append_block_flow(
    flow: list,
    blocks: list[_Block],
    styles: dict[str, ParagraphStyle],
    encode,
    have_unicode: bool,
) -> None:
    """Render parsed markdown blocks into a reportlab story flow.

    Numbered counter resets whenever we leave a numbered run, so
    two separate numbered lists in the same document don't continue
    each other's count.
    """
    bullet_char = "•" if have_unicode else "*"
    numbered_counter = 0
    last_kind: str = ""
    for block in blocks:
        text = encode(block.text)
        if block.kind == "numbered":
            if last_kind != "numbered":
                numbered_counter = 0
            numbered_counter += 1
        else:
            numbered_counter = 0
        if block.kind == "heading":
            style = styles.get(f"h{block.level}", styles["h4"])
            flow.append(Paragraph(text, style))
        elif block.kind == "bullet":
            flow.append(Paragraph(text, styles["bullet"], bulletText=bullet_char))
        elif block.kind == "numbered":
            flow.append(Paragraph(text, styles["numbered"], bulletText=f"{numbered_counter}."))
        elif block.kind == "quote":
            flow.append(Paragraph(text, styles["quote"]))
        else:
            flow.append(Paragraph(text, styles["body"]))
        last_kind = block.kind


def markdown_to_pdf(title: str, body_markdown: str) -> bytes:
    """Render a markdown body to PDF bytes.

    The ``title`` is set on the PDF metadata (so the OS/browser shows
    it in window chrome and tab titles) but is NOT rendered as a
    heading in the document body — operators expect "export PDF" to
    produce the document they wrote, not a cover page they didn't.

    Inline markdown formatting (bold / italic / code / links) is
    translated to reportlab's intrinsic markup tags AFTER xml-escape,
    so caller-controlled text can never inject reportlab markup of
    its own.
    """
    have_unicode = _ensure_unicode_font()
    font_name = _UNICODE_FONT_NAME if have_unicode else "Helvetica"
    encode = _make_pdf_encoder(have_unicode)
    styles = _pdf_styles(font_name)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=LETTER,
        leftMargin=0.75 * inch,
        rightMargin=0.75 * inch,
        topMargin=0.75 * inch,
        bottomMargin=0.75 * inch,
        title=title,
    )
    flow: list = []
    _append_block_flow(flow, _parse_markdown(body_markdown or ""), styles, encode, have_unicode)
    doc.build(flow)
    return buf.getvalue()


def render_pdf(report: Report, lookup: AssetLabelLookup) -> bytes:
    """Render ``report`` to PDF bytes.

    Layout: cover (title) -> parsed markdown body blocks ->
    "References" heading + one paragraph per asset_ref.

    Reports keep the title-as-cover layout because operators expect
    a generated narrative report to read like a deliverable, not
    like raw notes — distinct from the document workspace export
    where the title is just the document name.
    """
    have_unicode = _ensure_unicode_font()
    font_name = _UNICODE_FONT_NAME if have_unicode else "Helvetica"
    encode = _make_pdf_encoder(have_unicode)
    styles = _pdf_styles(font_name)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=LETTER,
        leftMargin=0.75 * inch,
        rightMargin=0.75 * inch,
        topMargin=0.75 * inch,
        bottomMargin=0.75 * inch,
        title=report.title,
    )
    flow: list = []
    flow.append(Paragraph(encode(report.title), styles["title"]))
    flow.append(Spacer(1, 6))
    _append_block_flow(
        flow, _parse_markdown(report.body_markdown or ""), styles, encode, have_unicode
    )
    if report.asset_refs:
        flow.append(Paragraph(encode("References"), styles["refs_header"]))
        for ref in report.asset_refs:
            flow.append(Paragraph(encode(_ref_line(ref, lookup)), styles["body"]))
    doc.build(flow)
    return buf.getvalue()


__all__ = [
    "AssetLabelLookup",
    "build_asset_label_lookup",
    "render_docx",
    "render_pdf",
]
