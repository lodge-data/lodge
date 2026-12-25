"""python-docx-only edit fallback used by write_actions when the UNO
sidecar is unavailable.

Split out of write_actions.py (move-only): regenerates document body
content from Markdown-ish plaintext using python-docx directly, so
``replace_text``/``append_text`` still work if the UNO sidecar is down.
"""

from __future__ import annotations

import re
from io import BytesIO
from typing import Any

from docx import Document as DocxDocument
from docx.shared import Inches, Pt


def _edit_docx_with_python_docx(
    current_bytes: bytes,
    *,
    text: str,
    append: bool,
) -> bytes:
    try:
        doc = DocxDocument(BytesIO(current_bytes))
    except Exception as exc:
        raise ValueError("failed to read current DOCX blob") from exc
    if not append:
        body = doc._body._element  # type: ignore[attr-defined]
        for child in list(body):
            if str(child.tag).endswith("}sectPr"):
                continue
            body.remove(child)
    _apply_document_defaults(doc)
    _append_structured_text(doc, text)
    out = BytesIO()
    doc.save(out)
    return out.getvalue()


def _apply_document_defaults(doc: Any) -> None:
    for section in doc.sections:
        section.top_margin = Inches(0.7)
        section.bottom_margin = Inches(0.7)
        section.left_margin = Inches(0.75)
        section.right_margin = Inches(0.75)
    try:
        normal = doc.styles["Normal"]
        normal.font.name = "Aptos"
        normal.font.size = Pt(10.5)
        for style_name in ("Heading 1", "Heading 2", "Heading 3"):
            doc.styles[style_name].font.name = "Aptos"
    except KeyError:
        return


def _append_structured_text(doc: Any, text: str) -> None:
    pending_table: list[list[str]] = []

    def flush_table() -> None:
        nonlocal pending_table
        if not pending_table:
            return
        max_cols = max(len(row) for row in pending_table)
        table = doc.add_table(rows=len(pending_table), cols=max_cols)
        table.style = "Table Grid"
        for row_index, row in enumerate(pending_table):
            for col_index in range(max_cols):
                cell = table.cell(row_index, col_index)
                cell.text = row[col_index] if col_index < len(row) else ""
                for paragraph in cell.paragraphs:
                    for run in paragraph.runs:
                        run.font.size = Pt(9)
                        if row_index == 0:
                            run.bold = True
        pending_table = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            flush_table()
            doc.add_paragraph("")
            continue
        table_row = _pipe_table_row(line)
        if table_row:
            pending_table.append(table_row)
            continue
        flush_table()
        heading_level = _heading_level(line)
        if heading_level is not None:
            doc.add_heading(_clean_heading_text(line), level=heading_level)
            continue
        bullet = _bullet_text(line)
        if bullet is not None:
            paragraph = doc.add_paragraph(style="List Bullet")
            paragraph.add_run(bullet)
            continue
        numbered = _numbered_text(line)
        if numbered is not None:
            paragraph = doc.add_paragraph(style="List Number")
            paragraph.add_run(numbered)
            continue
        paragraph = doc.add_paragraph(line)
        if len(line) < 90 and line.endswith(":"):
            paragraph.runs[0].bold = True
    flush_table()


def _pipe_table_row(line: str) -> list[str] | None:
    if "|" not in line:
        return None
    cells = [cell.strip() for cell in line.strip("|").split("|")]
    if len(cells) < 2:
        return None
    if all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
        return None
    return cells


def _heading_level(line: str) -> int | None:
    if line.startswith("# "):
        return 1
    if line.startswith("## "):
        return 2
    if line.startswith("### "):
        return 3
    if re.fullmatch(r"(appendix\s+[a-z0-9]+|section\s+\d+|part\s+\d+)\b.*", line, re.I):
        return 1
    if re.fullmatch(r"\d+\.\s+[A-Z][A-Za-z0-9 /,&()'’.-]{2,120}", line):
        return 1
    if re.fullmatch(r"\d+\.\d+\s+[A-Z][A-Za-z0-9 /,&()'’.-]{2,120}", line):
        return 2
    if len(line) <= 90 and line.isupper() and any(char.isalpha() for char in line):
        return 1
    return None


def _clean_heading_text(line: str) -> str:
    return re.sub(r"^#{1,3}\s+", "", line).strip()


def _bullet_text(line: str) -> str | None:
    match = re.match(r"^[-*]\s+(.+)$", line)
    return match.group(1).strip() if match else None


def _numbered_text(line: str) -> str | None:
    match = re.match(r"^\d+[.)]\s+(.+)$", line)
    return match.group(1).strip() if match else None
