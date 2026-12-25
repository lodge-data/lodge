"""Importable docx helpers, staged into the run_python sandbox as
``lodge_skills.docx`` when the docx skill is loaded.

Standalone by design: stdlib + python-docx + lxml only (the roots the
sandbox allows). No backend imports — this runs inside the jail.

Three modes, one render-and-verify spine:

- create:    new_document, add_section, add_figure, set_cover_page,
             add_toc, page_break, add_data_table
- edit:      find_replace_everywhere, clone_section, clone_table,
             delete_section, move_section
- transform: extract_tables_to_csv, merge_documents, split_by_heading,
             apply_style_pack

Plus normalize_base_font and audit_structure. Format conversion
(docx<->pdf/html/md) is a run_python action (convert_document), not a
library function, because it needs the LibreOffice sidecar the sandbox
cannot reach.
"""

from __future__ import annotations

import csv
import re
from copy import deepcopy
from typing import Any

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def _w(tag: str) -> str:
    return f"{{{_W_NS}}}{tag}"


def _open(source: Any):
    import docx

    if isinstance(source, str):
        return docx.Document(source), source
    return source, None


def _save_like(document, path: str | None, save_as: str | None) -> None:
    if save_as is not None:
        document.save(save_as)
    elif path is not None:
        document.save(path)


# --------------------------------------------------------------- create

def new_document(title: str | None = None):
    """Fresh document; optional Title heading. Returns the Document."""
    import docx

    document = docx.Document()
    if title:
        document.add_heading(title, level=0)
    return document


def add_section(document, heading: str, level: int = 1, body: Any = None):
    """Add a styled heading and optional narrative (str or list of str)."""
    document.add_heading(heading, level=level)
    if isinstance(body, str):
        if body.strip():
            document.add_paragraph(body)
    elif isinstance(body, (list, tuple)):
        for para in body:
            if str(para).strip():
                document.add_paragraph(str(para))
    return document


def add_figure(
    document,
    image_path: str,
    caption: str | None = None,
    width_in: float | None = None,
):
    """Insert an image with an optional caption paragraph."""
    from docx.shared import Inches

    if width_in:
        document.add_picture(image_path, width=Inches(width_in))
    else:
        document.add_picture(image_path)
    if caption:
        paragraph = document.add_paragraph(caption)
        try:
            paragraph.style = document.styles["Caption"]
        except Exception:
            if paragraph.runs:
                paragraph.runs[0].italic = True
    return document


def set_cover_page(document, title: str, subtitle: str | None = None, meta: Any = None):
    """Prepend a cover page (title, optional subtitle, meta lines) + page break.

    ``meta`` is an optional dict or list of strings printed under the title.
    Inserts before existing body content rather than appending.
    """
    body = document.element.body
    first = body[0] if len(body) else None

    blocks: list = []
    title_p = document.add_heading(title, level=0)
    blocks.append(title_p._p)
    if subtitle:
        sub = document.add_paragraph(subtitle)
        blocks.append(sub._p)
    meta_items: list[str] = []
    if isinstance(meta, dict):
        meta_items = [f"{k}: {v}" for k, v in meta.items()]
    elif isinstance(meta, (list, tuple)):
        meta_items = [str(m) for m in meta]
    for line in meta_items:
        blocks.append(document.add_paragraph(line)._p)
    brk = document.add_paragraph()
    _add_page_break_run(brk)
    blocks.append(brk._p)

    # Move the freshly-appended blocks to the front, in order.
    if first is not None:
        for element in blocks:
            body.remove(element)
        for offset, element in enumerate(blocks):
            first.addprevious(element)
    return document


def add_toc(document):
    """Insert a Table of Contents field (Word/LibreOffice populate on open)."""
    paragraph = document.add_paragraph()
    run = paragraph.add_run()
    begin = _el("w:fldChar", {"w:fldCharType": "begin"})
    instr = _el("w:instrText", {"xml:space": "preserve"}, text='TOC \\o "1-3" \\h \\z \\u')
    sep = _el("w:fldChar", {"w:fldCharType": "separate"})
    placeholder = _el("w:t", text="Right-click to update field.")
    end = _el("w:fldChar", {"w:fldCharType": "end"})
    r = run._r
    for child in (begin, instr, sep, placeholder, end):
        r.append(child)
    return document


def page_break(document):
    document.add_page_break()
    return document


def add_data_table(
    document,
    headers: list[str],
    rows: list[list[Any]],
    style: str | None = "Light Grid Accent 1",
    header_bold: bool = True,
):
    """Add a header+rows table from data. Returns the table."""
    table = document.add_table(rows=1, cols=len(headers))
    if style:
        try:
            table.style = style
        except Exception:
            pass
    header_cells = table.rows[0].cells
    for index, label in enumerate(headers):
        header_cells[index].text = str(label)
        if header_bold:
            for paragraph in header_cells[index].paragraphs:
                for run in paragraph.runs:
                    run.bold = True
    for row in rows:
        cells = table.add_row().cells
        for index in range(len(headers)):
            cells[index].text = "" if index >= len(row) or row[index] is None else str(row[index])
    return table


# ----------------------------------------------------------------- edit

def _own_text_nodes(paragraph) -> list:
    own: list = []
    for node in paragraph.iter(_w("t")):
        ancestor = node.getparent()
        while ancestor is not None and ancestor.tag != _w("p"):
            ancestor = ancestor.getparent()
        if ancestor is paragraph:
            own.append(node)
    return own


def _replace_in_paragraph(paragraph, mapping: dict[str, str]) -> int:
    nodes = _own_text_nodes(paragraph)
    if not nodes:
        return 0
    original = "".join(node.text or "" for node in nodes)
    updated = original
    replaced = 0
    for old, new in mapping.items():
        if old and old in updated:
            replaced += updated.count(old)
            updated = updated.replace(old, new)
    if updated == original:
        return 0
    nodes[0].text = updated
    nodes[0].set(_XML_SPACE, "preserve")
    for node in nodes[1:]:
        node.text = ""
    return replaced


def _part_elements(document) -> list:
    elements = [document.element.body]
    for section in document.sections:
        for attr in (
            "header",
            "footer",
            "first_page_header",
            "first_page_footer",
            "even_page_header",
            "even_page_footer",
        ):
            try:
                part = getattr(section, attr)
            except Exception:
                continue
            element = getattr(part, "_element", None)
            if element is not None:
                elements.append(element)
    return elements


def find_replace_everywhere(
    source: Any,
    mapping: Any,
    replacement: Any = None,
    save_as: str | None = None,
) -> int:
    """Replace text across body, tables, headers/footers, and text boxes.

    Two equivalent call forms:
        find_replace_everywhere(path, {"old": "new", ...}, save_as=...)
        find_replace_everywhere(path, "old", "new")          # single pair

    Handles words split across runs and text-box content python-docx cannot
    see. ``source`` is a path or open Document; returns the replacement count.
    When given a path it saves to ``save_as`` (or back to the path).
    """
    if isinstance(mapping, str):
        # (source, old, new) convenience form — the third positional is the
        # replacement, not save_as. Save back to the source path.
        mapping = {mapping: "" if replacement is None else str(replacement)}
    elif replacement is not None and save_as is None and isinstance(replacement, str):
        # (source, {dict}, "out.docx") — third positional is the output path.
        save_as = replacement
    document, path = _open(source)
    total = 0
    for element in _part_elements(document):
        for paragraph in element.iter(_w("p")):
            total += _replace_in_paragraph(paragraph, mapping)
    _save_like(document, path, save_as)
    return total


def clone_section(document, heading_text: str, times: int = 1):
    """Duplicate a heading and its content (to the next same/higher heading)."""
    span = _section_span(document, heading_text)
    if not span:
        raise ValueError(f"no heading matches {heading_text!r}")
    anchor = span[-1]
    for _ in range(times):
        clones = [deepcopy(element) for element in span]
        for clone in clones:
            anchor.addnext(clone)
            anchor = clone
    return document


def clone_table(document, index: int, times: int = 1):
    """Duplicate a table (by index) ``times`` times, in place."""
    if index < 0 or index >= len(document.tables):
        raise ValueError(f"table index {index} out of range (have {len(document.tables)})")
    tbl = document.tables[index]._tbl
    anchor = tbl
    for _ in range(times):
        clone = deepcopy(tbl)
        anchor.addnext(clone)
        anchor = clone
    return document


def delete_section(document, heading_text: str):
    """Remove a heading and its content span."""
    span = _section_span(document, heading_text)
    if not span:
        raise ValueError(f"no heading matches {heading_text!r}")
    for element in span:
        parent = element.getparent()
        if parent is not None:
            parent.remove(element)
    return document


def move_section(document, heading_text: str, before: str | None = None, after: str | None = None):
    """Move a section's span before/after another heading."""
    if (before is None) == (after is None):
        raise ValueError("pass exactly one of before= or after=")
    span = _section_span(document, heading_text)
    if not span:
        raise ValueError(f"no heading matches {heading_text!r}")
    target_text = before if before is not None else after
    assert target_text is not None
    target_span = _section_span(document, target_text)
    if not target_span:
        raise ValueError(f"no heading matches {target_text!r}")
    if target_span[0] in span:
        raise ValueError("target heading is inside the section being moved")
    body = document.element.body
    for element in span:
        body.remove(element)
    if before is not None:
        anchor = target_span[0]
        for element in span:
            anchor.addprevious(element)
    else:
        anchor = target_span[-1]
        for element in span:
            anchor.addnext(element)
            anchor = element
    return document


# ------------------------------------------------------------ transform

def extract_tables_to_csv(source: Any, out_prefix: str | None = None) -> list:
    """Return each table as a list of row-lists; optionally also write CSVs.

    When ``out_prefix`` is given, writes ``<out_prefix>_<n>.csv`` per table
    and returns the list of written paths; otherwise returns the row data.
    """
    document, _path = _open(source)
    tables = []
    for table in document.tables:
        rows = [[cell.text for cell in row.cells] for row in table.rows]
        tables.append(rows)
    if out_prefix is None:
        return tables
    written: list[str] = []
    for index, rows in enumerate(tables):
        path = f"{out_prefix}_{index}.csv"
        with open(path, "w", newline="", encoding="utf-8") as handle:
            csv.writer(handle).writerows(rows)
        written.append(path)
    return written


def merge_documents(paths: list[str], save_as: str, page_break_between: bool = True) -> dict:
    """Append several .docx into one — text, tables, and images. Saves to save_as.

    Returns {"path", "images_transferred"}. Embedded images are copied into
    the combined package with fresh, unique media partnames.
    """
    import docx

    base = docx.Document(paths[0])
    base_body = base.element.body
    transferred = 0
    for path in paths[1:]:
        if page_break_between:
            base.add_page_break()
        other = docx.Document(path)
        for element in list(other.element.body):
            if element.tag == _w("sectPr"):
                continue
            clone, count = _import_element(base, other, element)
            transferred += count
            base_body.append(clone)
    base.save(save_as)
    return {"path": save_as, "images_transferred": transferred}


def split_by_heading(source: Any, level: int = 1, out_prefix: str = "outputs/part") -> list:
    """Split into one .docx per heading at ``level``. Returns written paths.

    Text, tables, and images transfer to each part. Confirm with
    verify_document.
    """
    import docx

    document, _path = _open(source)
    body = document.element.body
    segments: list[list] = []
    current: list | None = None
    for element in list(body):
        if element.tag == _w("sectPr"):
            continue
        lvl = _element_heading_level(element)
        if lvl is not None and lvl <= level:
            current = [element]
            segments.append(current)
        elif current is not None:
            current.append(element)
    written: list[str] = []
    for index, segment in enumerate(segments):
        part = docx.Document()
        for element in list(part.element.body):
            if element.tag != _w("sectPr"):
                part.element.body.remove(element)
        for element in segment:
            clone, _count = _import_element(part, document, element)
            part.element.body.append(clone)
        path = f"{out_prefix}_{index}.docx"
        part.save(path)
        written.append(path)
    return written


def apply_style_pack(document, styles: dict[str, dict[str, Any]]):
    """Set font/size/color on named styles, e.g.
    {"Heading 1": {"name": "Calibri", "size_pt": 16, "color": "1F4E79"}}.
    """
    from docx.shared import Pt, RGBColor

    for style_name, spec in styles.items():
        try:
            style = document.styles[style_name]
        except KeyError:
            continue
        font = style.font
        if spec.get("name"):
            font.name = spec["name"]
        if spec.get("size_pt"):
            font.size = Pt(float(spec["size_pt"]))
        if spec.get("color"):
            font.color.rgb = RGBColor.from_string(str(spec["color"]).lstrip("#"))
        if "bold" in spec:
            font.bold = bool(spec["bold"])
    return document


# --------------------------------------------------------- read / report

def audit_structure(source: Any) -> dict[str, Any]:
    """An objective structural read of a document (advisory, not a gate)."""
    document, _path = _open(source)
    headings: list[dict[str, Any]] = []
    word_count = 0
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        level = _heading_level_style(getattr(getattr(paragraph, "style", None), "name", ""))
        if level is not None and text:
            headings.append({"level": level, "text": text[:120]})
        elif text:
            word_count += len(text.split())
    empty_tables = total_cells = blank_cells = 0
    for table in document.tables:
        if len(table.rows) < 2:
            empty_tables += 1
        for row in table.rows:
            for cell in row.cells:
                total_cells += 1
                if not cell.text.strip():
                    blank_cells += 1
    drawings = document.element.body.findall(".//" + _w("drawing"))
    missing_alt = sum(1 for d in drawings if _drawing_missing_alt(d))
    return {
        "headings": headings,
        "heading_count": len(headings),
        "paragraph_count": len(document.paragraphs),
        "narrative_word_count": word_count,
        "table_count": len(document.tables),
        "tables_with_under_two_rows": empty_tables,
        "table_cells": total_cells,
        "blank_table_cells": blank_cells,
        "images": len(drawings),
        "images_missing_alt_text": missing_alt,
    }


def normalize_base_font(document, name: str | None = None, size_pt: float | None = None):
    """Set one consistent default font on the Normal style. Mutates document."""
    from docx.shared import Pt

    style = document.styles["Normal"]
    if name:
        style.font.name = name
    if size_pt:
        style.font.size = Pt(size_pt)
    return document


# -------------------------------------------------------------- internal

def _el(tag: str, attrs: dict[str, str] | None = None, text: str | None = None):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    element = OxmlElement(tag)
    for key, value in (attrs or {}).items():
        element.set(qn(key), value)
    if text is not None:
        element.text = text
    return element


def _add_page_break_run(paragraph):
    run = paragraph.add_run()
    run._r.append(_el("w:br", {"w:type": "page"}))


def _heading_level_style(style_name: Any) -> int | None:
    name = str(style_name or "")
    if name == "Title":
        return 0
    match = re.fullmatch(r"heading\s+(\d+)", name, re.IGNORECASE)
    return int(match.group(1)) if match else None


def _element_heading_level(element) -> int | None:
    if element.tag != _w("p"):
        return None
    style = element.find(f"{_w('pPr')}/{_w('pStyle')}")
    if style is None:
        return None
    val = style.get(_w("val")) or ""
    if val.lower() in ("title",):
        return 0
    match = re.fullmatch(r"heading\s*(\d+)", val, re.IGNORECASE) or re.fullmatch(
        r"heading(\d+)", val, re.IGNORECASE
    )
    return int(match.group(1)) if match else None


def _section_span(document, heading_text: str) -> list:
    """Body elements from a matching heading to the next same/higher heading."""
    body = document.element.body
    children = [el for el in body if el.tag != _w("sectPr")]
    start = None
    start_level = None
    needle = " ".join(heading_text.split()).casefold()
    for index, element in enumerate(children):
        level = _element_heading_level(element)
        if level is not None:
            text = "".join(t.text or "" for t in element.iter(_w("t")))
            if needle in " ".join(text.split()).casefold():
                start, start_level = index, level
                break
    if start is None:
        return []
    assert start_level is not None
    span = [children[start]]
    for element in children[start + 1 :]:
        level = _element_heading_level(element)
        if level is not None and level <= start_level:
            break
        span.append(element)
    return span


def _drawing_missing_alt(drawing) -> bool:
    docpr = drawing.findall(f".//{{{_WP_NS}}}docPr")
    if not docpr:
        return True
    descr = (docpr[0].get("descr") or "").strip()
    title = (docpr[0].get("title") or "").strip()
    return not descr and not title


_BLIP_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_R_EMBED = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"


def _import_element(target_doc, source_doc, element) -> tuple[Any, int]:
    """Deep-copy a body element into target, transferring embedded images.

    Returns (clone, images_transferred). Each image relationship is copied
    into the target package with a fresh, unique media partname and a new
    relationship id (python-docx's image-part allocator reuses image1.png on
    a loaded document, which would otherwise collide). If a single image
    cannot be transferred, its drawing run is dropped so the result is never
    a broken reference.
    """
    clone = deepcopy(element)
    transferred = 0
    for blip in list(clone.iter(f"{{{_BLIP_NS}}}blip")):
        rid = blip.get(_R_EMBED)
        if not rid:
            continue
        try:
            source_part = source_doc.part.related_parts[rid]
            new_rid = _copy_image_part(target_doc, source_part)
            blip.set(_R_EMBED, new_rid)
            transferred += 1
        except Exception:
            _drop_drawing_run(blip)
    return clone, transferred


def _copy_image_part(target_doc, source_image_part) -> str:
    """Add a source image to target with a unique partname; return the new rId."""
    from docx.image.image import Image
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.parts.image import ImagePart

    blob = source_image_part.blob
    image = Image.from_blob(blob)
    partname = target_doc.part.package.next_partname(f"/word/media/image%d.{image.ext}")
    image_part = ImagePart.from_image(image, partname)
    return target_doc.part.relate_to(image_part, RT.IMAGE)


def _drop_drawing_run(blip) -> None:
    ancestor = blip.getparent()
    while ancestor is not None and ancestor.tag != _w("r"):
        ancestor = ancestor.getparent()
    if ancestor is not None:
        run_parent = ancestor.getparent()
        if run_parent is not None:
            run_parent.remove(ancestor)


__all__ = [
    "new_document",
    "add_section",
    "add_figure",
    "set_cover_page",
    "add_toc",
    "page_break",
    "add_data_table",
    "find_replace_everywhere",
    "clone_section",
    "clone_table",
    "delete_section",
    "move_section",
    "extract_tables_to_csv",
    "merge_documents",
    "split_by_heading",
    "apply_style_pack",
    "audit_structure",
    "normalize_base_font",
]
