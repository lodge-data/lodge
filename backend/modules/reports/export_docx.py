"""DOCX rendering for report exports."""

from __future__ import annotations

import io
from typing import Any, Optional

from docx import Document as DocxDocument
from docx.shared import Pt

from backend.models.documents.reports import Report
from backend.modules.reports.export_labels import AssetLabelLookup, ref_line
from backend.modules.reports.export_markdown import parse_markdown


def _docx_add_paragraph(doc: Any, text: str, style: Optional[str] = None) -> None:
    para = doc.add_paragraph(style=style) if style else doc.add_paragraph()
    run = para.add_run(text)
    if style is None:
        # python-docx default is 11pt Calibri; keep it explicit so
        # the output is reproducible across template environments.
        run.font.size = Pt(11)


def render_docx(report: Report, lookup: AssetLabelLookup) -> bytes:
    """Render ``report`` to DOCX bytes. Preserves full Unicode."""
    doc = DocxDocument()
    doc.core_properties.title = report.title

    # Title uses the built-in Title style (larger, centered by the
    # template). Everything else uses standard heading / normal
    # styles so downstream Word users can restyle in one click.
    title = doc.add_paragraph(report.title, style="Title")
    title.runs[0].bold = True

    for block in parse_markdown(report.body_markdown or ""):
        if block.kind == "heading":
            # python-docx exposes "Heading 1".."Heading 9". Clamp
            # to 1..4 to match the parser's supported depth.
            style = f"Heading {min(max(block.level, 1), 4)}"
            _docx_add_paragraph(doc, block.text, style=style)
        elif block.kind == "bullet":
            _docx_add_paragraph(doc, block.text, style="List Bullet")
        else:
            _docx_add_paragraph(doc, block.text)

    if report.asset_refs:
        _docx_add_paragraph(doc, "References", style="Heading 2")
        for ref in report.asset_refs:
            _docx_add_paragraph(doc, ref_line(ref, lookup))

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
