"""Element and chunk metadata helpers for Unstructured ingestion."""

from __future__ import annotations

from html import escape
from html.parser import HTMLParser
from typing import Any, Optional

from backend.core.ingestion.partition_types import Chunk, Element

_ALLOWED_HTML_TAGS = {
    "table",
    "thead",
    "tbody",
    "tfoot",
    "tr",
    "th",
    "td",
    "caption",
    "br",
}
_ALLOWED_HTML_ATTRS = {"colspan", "rowspan", "scope"}
_ALLOWED_SCOPE_VALUES = {"col", "row", "colgroup", "rowgroup"}
_DROP_HTML_CONTENT_TAGS = {"script", "style", "iframe", "object", "embed", "svg", "math"}


def metadata_dict(obj: Any) -> dict[str, Any]:
    metadata = getattr(obj, "metadata", None)
    if metadata is None:
        return {}
    if hasattr(metadata, "to_dict"):
        raw = metadata.to_dict()
    elif isinstance(metadata, dict):
        raw = dict(metadata)
    else:
        return {}
    return _json_safe(raw)


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except Exception:
            pass
    return str(value)


class _ElementHtmlSanitizer(HTMLParser):
    """Small allowlist sanitizer for Unstructured table HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._drop_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        normalized = tag.lower()
        if normalized in _DROP_HTML_CONTENT_TAGS:
            self._drop_depth += 1
            return
        if self._drop_depth:
            return
        if normalized not in _ALLOWED_HTML_TAGS:
            return
        safe_attrs: list[str] = []
        for name, value in attrs:
            attr_name = name.lower()
            if attr_name not in _ALLOWED_HTML_ATTRS or value is None:
                continue
            attr_value = value.strip().lower()
            if attr_name in {"colspan", "rowspan"}:
                try:
                    span = int(attr_value)
                except ValueError:
                    continue
                if not 1 <= span <= 100:
                    continue
                attr_value = str(span)
            elif attr_name == "scope" and attr_value not in _ALLOWED_SCOPE_VALUES:
                continue
            safe_attrs.append(f' {attr_name}="{escape(attr_value, quote=True)}"')
        self.parts.append(f"<{normalized}{''.join(safe_attrs)}>")

    def handle_endtag(self, tag: str) -> None:
        normalized = tag.lower()
        if normalized in _DROP_HTML_CONTENT_TAGS and self._drop_depth:
            self._drop_depth -= 1
            return
        if self._drop_depth:
            return
        if normalized in _ALLOWED_HTML_TAGS and normalized != "br":
            self.parts.append(f"</{normalized}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_data(self, data: str) -> None:
        if self._drop_depth:
            return
        self.parts.append(escape(data, quote=False))

    def handle_entityref(self, name: str) -> None:
        if self._drop_depth:
            return
        self.parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._drop_depth:
            return
        self.parts.append(f"&#{name};")


def _sanitize_text_as_html(raw: str) -> str:
    parser = _ElementHtmlSanitizer()
    parser.feed(raw)
    parser.close()
    return "".join(parser.parts)


def _element_type(raw: Any) -> str:
    category = getattr(raw, "category", None)
    if isinstance(category, str) and category:
        return category
    return type(raw).__name__


def element_id(raw: Any, index: int, metadata: dict[str, Any]) -> str:
    for candidate in (
        getattr(raw, "id", None),
        metadata.get("element_id"),
        metadata.get("id"),
    ):
        if candidate:
            return str(candidate)[:256]
    return f"element-{index}"


def _page_number(metadata: dict[str, Any]) -> Optional[int]:
    raw = metadata.get("page_number")
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _text_as_html(metadata: dict[str, Any]) -> Optional[str]:
    raw = metadata.get("text_as_html")
    return _sanitize_text_as_html(str(raw)) if raw else None


def _parent_element_id(metadata: dict[str, Any]) -> Optional[str]:
    for key in ("parent_id", "parent_element_id"):
        value = metadata.get(key)
        if value:
            return str(value)[:256]
    return None


def _title_depth(metadata: dict[str, Any]) -> int:
    raw = metadata.get("category_depth")
    if raw is None:
        return 0
    try:
        depth = int(raw)
    except (TypeError, ValueError):
        depth = 0
    return max(0, depth)


def normalize_elements(raw_elements: list[Any]) -> list[Element]:
    normalized: list[Element] = []
    section_stack: list[str] = []
    for idx, raw in enumerate(raw_elements):
        metadata = metadata_dict(raw)
        text = (getattr(raw, "text", "") or "").strip()
        element_type = _element_type(raw)
        if element_type == "Title" and text:
            depth = _title_depth(metadata)
            section_stack = section_stack[:depth]
            section_stack.append(text[:256])
            section_path = list(section_stack)
        else:
            section_path = list(section_stack)
        normalized.append(
            Element(
                element_id=element_id(raw, idx, metadata),
                index=idx,
                element_type=element_type,
                text=text,
                text_as_html=_text_as_html(metadata),
                parent_element_id=_parent_element_id(metadata),
                section_path=section_path,
                page_number=_page_number(metadata),
                metadata_json={
                    k: v for k, v in metadata.items() if k not in {"orig_elements", "text_as_html"}
                },
            )
        )
    return normalized


def _orig_elements(raw_chunk: Any) -> list[Any]:
    metadata = getattr(raw_chunk, "metadata", None)
    if metadata is None:
        return []
    raw = getattr(metadata, "orig_elements", None)
    if raw is None and isinstance(metadata, dict):
        raw = metadata.get("orig_elements")
    if isinstance(raw, list):
        return raw
    return []


def _dedupe(values: list[Any]) -> list[Any]:
    out: list[Any] = []
    seen: set[str] = set()
    for value in values:
        key = str(value)
        if key in seen:
            continue
        seen.add(key)
        out.append(value)
    return out


def chunk_metadata(
    raw_chunk: Any,
    normalized_by_id: dict[str, Element],
    *,
    chunking_strategy: str,
    mapping_status: str,
) -> dict[str, Any]:
    raw_sources = _orig_elements(raw_chunk)
    source_elements: list[Element] = []
    for source in raw_sources:
        source_metadata = metadata_dict(source)
        source_id = element_id(source, -1, source_metadata)
        normalized = normalized_by_id.get(source_id)
        if normalized is not None:
            source_elements.append(normalized)

    chunk_metadata = metadata_dict(raw_chunk)
    chunk_metadata.pop("orig_elements", None)
    section_path: list[str] = []
    for source in source_elements:
        if source.section_path:
            section_path = source.section_path
            break
    page_numbers = _dedupe(
        [source.page_number for source in source_elements if source.page_number is not None]
    )
    return {
        "chunking_strategy": chunking_strategy,
        "mapping_status": "mapped" if source_elements else mapping_status,
        "section_path": section_path,
        "element_ids": [source.element_id for source in source_elements],
        "element_indexes": [source.index for source in source_elements],
        "element_types": _dedupe([source.element_type for source in source_elements]),
        "page_numbers": page_numbers,
        "unstructured_metadata": chunk_metadata,
    }


def structure_summary(
    elements: list[Element],
    chunks: list[Chunk],
    *,
    parser: str = "unstructured",
    chunking_strategy: str = "by_title",
) -> dict[str, Any]:
    counts: dict[str, int] = {}
    pages: set[int] = set()
    outline: list[dict[str, Any]] = []
    for element in elements:
        counts[element.element_type] = counts.get(element.element_type, 0) + 1
        if element.page_number is not None:
            pages.add(element.page_number)
        if element.element_type == "Title" and element.text:
            outline.append(
                {
                    "element_index": element.index,
                    "title": element.text[:256],
                    "section_path": element.section_path,
                    "page_number": element.page_number,
                }
            )
    return {
        "parser": parser,
        "chunking_strategy": chunking_strategy,
        "element_count": len(elements),
        "chunk_count": len(chunks),
        "element_type_counts": counts,
        "page_count": len(pages),
        "pages": sorted(pages),
        "table_count": counts.get("Table", 0),
        "outline": outline[:100],
        "outline_truncated": len(outline) > 100,
    }


__all__ = [
    "chunk_metadata",
    "element_id",
    "metadata_dict",
    "normalize_elements",
    "structure_summary",
]
