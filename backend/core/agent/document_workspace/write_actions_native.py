"""Native DOCX package inspection/replacement helpers for write_actions.

Split out of write_actions.py (move-only): operates directly on the DOCX
zip package (word/*.xml text nodes) rather than regenerating documents
from Markdown, so tables, text boxes, styles, headers, relationships, and
page settings remain intact.
"""

# mypy: disable-error-code=attr-defined

from __future__ import annotations

import html
import re
from io import BytesIO
from typing import Any
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from docx import Document as DocxDocument


def _coerce_native_replacements(value: Any) -> list[dict[str, str]] | dict[str, Any]:
    if not isinstance(value, list) or not value:
        return {"error": "replacements must be a non-empty list"}
    replacements: list[dict[str, str]] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            return {"error": f"replacements[{index}] must be an object"}
        find_text = item.get("find_text")
        replace_with = item.get("replace_with")
        if not isinstance(find_text, str) or not find_text:
            return {"error": f"replacements[{index}].find_text must be a non-empty string"}
        if not isinstance(replace_with, str):
            return {"error": f"replacements[{index}].replace_with must be a string"}
        replacements.append({"find_text": find_text, "replace_with": replace_with})
    return replacements


def _inspect_docx_native(current_bytes: bytes) -> dict[str, Any]:
    try:
        doc = DocxDocument(BytesIO(current_bytes))
    except Exception as exc:
        raise ValueError("failed to read current DOCX blob") from exc
    paragraphs = [paragraph.text for paragraph in doc.paragraphs if paragraph.text.strip()]
    tables: list[dict[str, Any]] = []
    for table_index, table in enumerate(doc.tables):
        preview_rows: list[list[str]] = []
        for row in table.rows[:8]:
            preview_rows.append([cell.text.strip() for cell in row.cells])
        tables.append(
            {
                "index": table_index,
                "row_count": len(table.rows),
                "column_count": len(table.columns),
                "preview_rows": preview_rows,
            }
        )
    all_text_nodes = _docx_text_nodes(current_bytes)
    docx_only_text = [text for text in all_text_nodes if text and text not in paragraphs]
    placeholder_candidates = _placeholder_candidates(all_text_nodes)
    return {
        "artifact_contract": (
            "Native DOCX package inspection. Preserve this package for styled "
            "templates/prior outputs; do not flatten to Markdown unless there is "
            "no native artifact to preserve."
        ),
        "paragraph_count": len(doc.paragraphs),
        "paragraph_samples": paragraphs[:40],
        "table_count": len(doc.tables),
        "tables": tables[:12],
        "native_text_node_count": len(all_text_nodes),
        "native_text_samples": docx_only_text[:40],
        "placeholder_candidates": placeholder_candidates[:80],
        "recommended_next_actions": [
            "native_replace for literal template/placeholders edits",
            "replace_text_at for one surgical body edit",
            "render_check after edits before completion",
        ],
        "download_formats": ["docx", "pdf"],
    }


def _docx_text_nodes(current_bytes: bytes) -> list[str]:
    try:
        with ZipFile(BytesIO(current_bytes)) as zin:
            names = [
                name
                for name in zin.namelist()
                if name.startswith("word/") and name.endswith(".xml")
            ]
            texts: list[str] = []
            for name in names:
                try:
                    xml = zin.read(name).decode("utf-8")
                except UnicodeDecodeError:
                    continue
                matches = re.findall(r"<w:t(?:\s[^>]*)?>(.*?)</w:t>", xml)
                texts.extend(html.unescape(match) for match in matches)
            return [text for text in texts if text.strip()]
    except BadZipFile as exc:
        raise ValueError("current workspace blob is not a valid DOCX package") from exc


def _placeholder_candidates(texts: list[str]) -> list[str]:
    seen: set[str] = set()
    candidates: list[str] = []
    patterns = (
        re.compile(r"x{3,}", re.IGNORECASE),
        re.compile(r"\[[^\[\]]{2,80}\]"),
        re.compile(r"\{\{[^{}]{2,80}\}\}"),
        re.compile(r"<[^<>]{2,80}>"),
        re.compile(r"\b(TBD|TODO|PLACEHOLDER|INSERT|ENTER)\b", re.IGNORECASE),
    )
    for text in texts:
        stripped = " ".join(text.split())
        if not stripped or stripped in seen:
            continue
        if any(pattern.search(stripped) for pattern in patterns):
            seen.add(stripped)
            candidates.append(stripped)
    return candidates


def _replace_docx_text_nodes(
    current_bytes: bytes,
    replacements: list[dict[str, str]],
) -> tuple[bytes, dict[str, int]]:
    counts = {item["find_text"]: 0 for item in replacements}
    try:
        with ZipFile(BytesIO(current_bytes)) as zin:
            output = BytesIO()
            with ZipFile(output, "w", ZIP_DEFLATED) as zout:
                for info in zin.infolist():
                    data = zin.read(info.filename)
                    if info.filename.startswith("word/") and info.filename.endswith(".xml"):
                        text = data.decode("utf-8")
                        for item in replacements:
                            escaped_find = html.escape(item["find_text"], quote=False)
                            escaped_replace = html.escape(item["replace_with"], quote=False)
                            next_text, count = _replace_xml_text_literal(
                                text,
                                escaped_find,
                                escaped_replace,
                            )
                            if count == 0 and escaped_find != item["find_text"]:
                                next_text, count = _replace_xml_text_literal(
                                    next_text,
                                    item["find_text"],
                                    item["replace_with"],
                                )
                            counts[item["find_text"]] += count
                            text = next_text
                        data = text.encode("utf-8")
                    zout.writestr(info, data)
            return output.getvalue(), counts
    except BadZipFile as exc:
        raise ValueError("current workspace blob is not a valid DOCX package") from exc
    except UnicodeDecodeError as exc:
        raise ValueError("current DOCX contains non-UTF8 XML parts") from exc


def _replace_xml_text_literal(xml: str, find_text: str, replace_with: str) -> tuple[str, int]:
    pattern = re.compile(r"(<w:t(?:\s[^>]*)?>)(.*?)(</w:t>)")
    matches = list(pattern.finditer(xml))
    if not matches:
        return xml, 0
    token_texts = [match.group(2) for match in matches]
    count = 0
    while True:
        full_text = "".join(token_texts)
        start = full_text.find(find_text)
        if start < 0:
            break
        end = start + len(find_text)
        start_token, start_offset = _locate_text_token(token_texts, start, prefer_previous=False)
        end_token, end_offset = _locate_text_token(token_texts, end, prefer_previous=True)
        token_texts[start_token] = (
            token_texts[start_token][:start_offset]
            + replace_with
            + token_texts[end_token][end_offset:]
        )
        for index in range(start_token + 1, end_token + 1):
            token_texts[index] = ""
        count += 1
    if count == 0:
        return xml, 0
    parts: list[str] = []
    cursor = 0
    for index, match in enumerate(matches):
        parts.append(xml[cursor : match.start()])
        parts.append(f"{match.group(1)}{token_texts[index]}{match.group(3)}")
        cursor = match.end()
    parts.append(xml[cursor:])
    return "".join(parts), count


def _locate_text_token(
    token_texts: list[str],
    absolute_offset: int,
    *,
    prefer_previous: bool,
) -> tuple[int, int]:
    cursor = 0
    for index, text in enumerate(token_texts):
        next_cursor = cursor + len(text)
        if absolute_offset < next_cursor or (
            absolute_offset == next_cursor and prefer_previous
        ):
            return index, absolute_offset - cursor
        cursor = next_cursor
    if not token_texts:
        return 0, 0
    return len(token_texts) - 1, len(token_texts[-1])


def _extract_docx_text_for_cache(current_bytes: bytes) -> str:
    try:
        doc = DocxDocument(BytesIO(current_bytes))
    except Exception:
        return "\n\n".join(_docx_text_nodes(current_bytes))
    parts: list[str] = []
    for paragraph in doc.paragraphs:
        if paragraph.text.strip():
            parts.append(paragraph.text.strip())
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n\n".join(parts)


def _pdf_page_count(pdf_bytes: bytes) -> int | None:
    try:
        from pypdf import PdfReader

        return len(PdfReader(BytesIO(pdf_bytes)).pages)
    except Exception:
        return None


# How many leading pages to rasterize for the inline render preview, and at what
# resolution. Kept small so the base64 payload that rides along in the tool
# result stays modest while still being legible as a thumbnail in the chat.
_RENDER_PREVIEW_MAX_PAGES = 3
_RENDER_PREVIEW_DPI = 110


def _render_pdf_page_images(pdf_bytes: bytes) -> list[str]:
    """Rasterize the first few PDF pages to ``data:image/png;base64`` URLs.

    Best-effort: a missing poppler binary or a malformed PDF yields an empty
    list rather than failing the render check, since the page preview is a
    convenience layered on top of the already-successful PDF conversion.
    """
    from backend.core.wopi.pdf_preview import rasterize_pdf_pages

    try:
        return rasterize_pdf_pages(
            pdf_bytes,
            dpi=_RENDER_PREVIEW_DPI,
            max_pages=_RENDER_PREVIEW_MAX_PAGES,
        )
    except Exception:  # noqa: BLE001 - preview is a convenience, never fatal
        return []
