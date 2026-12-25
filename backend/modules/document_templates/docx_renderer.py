"""DOCX template rendering for generated document workspaces."""

from __future__ import annotations

import io
import re
from copy import deepcopy
from typing import Any, Iterable

from docx import Document as DocxDocument
from docx.table import _Row

SCALAR_RE = re.compile(r"(?:\{\{\s*([A-Za-z_][\w.]*)\s*\}\}|\$\{([A-Za-z_][\w.]*)\})")
LOOP_START_RE = re.compile(r"\{\{\#\s*([A-Za-z_][\w.]*)\s*\}\}")
LOOP_END_RE = re.compile(r"\{\{/\s*([A-Za-z_][\w.]*)\s*\}\}")


class DocxTemplateError(ValueError):
    """Raised when a DOCX template cannot be rendered safely."""


def discover_template_variables(template_bytes: bytes) -> dict[str, Any]:
    doc = _load_doc(template_bytes)
    scalars: set[str] = set()
    repeats: set[str] = set()
    for text in _iter_text_surfaces(doc):
        scalars.update(_scalar_names(text))
        repeats.update(match.group(1) for match in LOOP_START_RE.finditer(text))
    return {
        "scalars": sorted(scalars - repeats),
        "repeats": sorted(repeats),
        "syntax": {
            "scalar": ["{{ field_name }}", "${field_name}"],
            "repeat_row": "{{#items}} ... {{/items}}",
        },
    }


def render_docx_template(template_bytes: bytes, context: dict[str, Any]) -> tuple[bytes, str]:
    doc = _load_doc(template_bytes)
    _render_tables(doc, context)
    for paragraph in doc.paragraphs:
        _replace_paragraph_text(paragraph, context)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                _render_cell(cell, context)
    output = io.BytesIO()
    doc.save(output)
    text = "\n".join(part for part in _iter_text_surfaces(doc) if part.strip())
    return output.getvalue(), text


def _load_doc(template_bytes: bytes):
    try:
        return DocxDocument(io.BytesIO(template_bytes))
    except Exception as exc:
        raise DocxTemplateError("Template must be a readable .docx file") from exc


def _iter_text_surfaces(doc) -> Iterable[str]:
    for paragraph in doc.paragraphs:
        yield paragraph.text
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    yield paragraph.text


def _scalar_names(text: str) -> set[str]:
    names: set[str] = set()
    for match in SCALAR_RE.finditer(text):
        names.add(match.group(1) or match.group(2))
    return names


def _resolve(context: dict[str, Any], dotted: str) -> Any:
    current: Any = context
    for part in dotted.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        else:
            current = getattr(current, part, None)
        if current is None:
            return ""
    return current


def _format_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (dict, list)):
        import json

        return json.dumps(value, ensure_ascii=False, indent=2)
    return str(value)


def _replace_text(text: str, context: dict[str, Any]) -> str:
    text = LOOP_START_RE.sub("", text)
    text = LOOP_END_RE.sub("", text)

    def repl(match: re.Match[str]) -> str:
        return _format_value(_resolve(context, match.group(1) or match.group(2)))

    return SCALAR_RE.sub(repl, text)


def _replace_paragraph_text(paragraph, context: dict[str, Any]) -> None:
    if not paragraph.runs:
        return
    original = paragraph.text
    replaced = _replace_text(original, context)
    if replaced == original:
        return
    paragraph.runs[0].text = replaced
    for run in paragraph.runs[1:]:
        run.text = ""


def _render_cell(cell, context: dict[str, Any]) -> None:
    for paragraph in cell.paragraphs:
        _replace_paragraph_text(paragraph, context)
    for table in cell.tables:
        _render_tables_in_table(table, context)


def _render_tables(doc, context: dict[str, Any]) -> None:
    for table in doc.tables:
        _render_tables_in_table(table, context)


def _render_tables_in_table(table, context: dict[str, Any]) -> None:
    for row_index in range(len(table.rows) - 1, -1, -1):
        row = table.rows[row_index]
        row_text = "\n".join(cell.text for cell in row.cells)
        start = LOOP_START_RE.search(row_text)
        end = LOOP_END_RE.search(row_text)
        if not start and not end:
            continue
        if not start or not end or start.group(1) != end.group(1):
            raise DocxTemplateError(
                "Repeated table rows must contain matching {{#name}} and {{/name}} markers"
            )
        items = _resolve(context, start.group(1))
        if items in ("", None):
            items = []
        if not isinstance(items, list):
            raise DocxTemplateError(f"Template repeat {start.group(1)!r} requires a list value")
        parent = table._tbl
        template_tr = row._tr
        insert_at = list(parent).index(template_tr)
        parent.remove(template_tr)
        for offset, item in enumerate(items):
            item_context = {**context, **(item if isinstance(item, dict) else {"item": item})}
            new_tr = deepcopy(template_tr)
            parent.insert(insert_at + offset, new_tr)
            rendered_row = _Row(new_tr, table)
            for cell in rendered_row.cells:
                _render_cell(cell, item_context)


__all__ = ["DocxTemplateError", "discover_template_variables", "render_docx_template"]
