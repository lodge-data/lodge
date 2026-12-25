"""RSS, Atom, and JSON Feed extraction for web-corpus crawls."""

from __future__ import annotations

import json
from typing import Any

import feedparser  # type: ignore[import-untyped]
from bs4 import BeautifulSoup

from backend.modules.web_corpus.extract import ExtractedElement, ExtractedLink, ExtractedPage
from backend.modules.web_corpus.text_cleaning import strip_nul_text

MAX_FEED_ENTRIES = 1_000
MAX_ENTRY_TEXT_CHARS = 20_000
FEED_CONTENT_TYPE_HINTS = (
    "application/atom+xml",
    "application/feed+json",
    "application/json",
    "application/rss+xml",
    "application/xml",
    "text/xml",
)


def extract_feed(content: bytes, content_type: str | None) -> ExtractedPage | None:
    """Extract feed entries as structured page content and frontier links."""

    if not _looks_like_feed(content, content_type):
        return None
    if _looks_json_feed(content, content_type):
        parsed_json = _extract_json_feed(content)
        if parsed_json is not None:
            return parsed_json
    return _extract_xml_feed(content)


def looks_feed_content_type(content_type: str | None) -> bool:
    lowered = (content_type or "").lower()
    return any(hint in lowered for hint in FEED_CONTENT_TYPE_HINTS)


def _extract_xml_feed(content: bytes) -> ExtractedPage | None:
    parsed = feedparser.parse(content)
    entries = list(getattr(parsed, "entries", None) or [])
    feed = getattr(parsed, "feed", None) or {}
    feed_title = _text(feed, "title")
    feed_description = _text(feed, "description") or _text(feed, "subtitle")
    feed_link = _text(feed, "link")
    if not entries and not (feed_title and feed_link):
        return None

    elements = _feed_header_elements(feed_title=feed_title, feed_description=feed_description)
    links: list[ExtractedLink] = []
    markdown_lines: list[str] = []
    if feed_title:
        markdown_lines.extend([f"# {feed_title}", ""])
    if feed_description:
        markdown_lines.extend([feed_description, ""])

    for entry in entries[:MAX_FEED_ENTRIES]:
        item = _xml_entry(entry)
        _append_entry(markdown_lines=markdown_lines, elements=elements, links=links, item=item)

    return _page_from_parts(
        title=feed_title,
        description=feed_description,
        canonical_url=feed_link,
        markdown_lines=markdown_lines,
        elements=elements,
        links=links,
    )


def _extract_json_feed(content: bytes) -> ExtractedPage | None:
    try:
        payload = json.loads(content.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    items = payload.get("items")
    if not isinstance(items, list):
        return None
    feed_title = _clean(payload.get("title"))
    feed_description = _clean(payload.get("description"))
    feed_link = _clean(payload.get("home_page_url") or payload.get("feed_url"))
    if not items and not (feed_title and feed_link):
        return None

    elements = _feed_header_elements(feed_title=feed_title, feed_description=feed_description)
    links: list[ExtractedLink] = []
    markdown_lines: list[str] = []
    if feed_title:
        markdown_lines.extend([f"# {feed_title}", ""])
    if feed_description:
        markdown_lines.extend([feed_description, ""])

    for entry in items[:MAX_FEED_ENTRIES]:
        if isinstance(entry, dict):
            item = _json_entry(entry)
            _append_entry(markdown_lines=markdown_lines, elements=elements, links=links, item=item)

    return _page_from_parts(
        title=feed_title,
        description=feed_description,
        canonical_url=feed_link,
        markdown_lines=markdown_lines,
        elements=elements,
        links=links,
    )


def _xml_entry(entry: Any) -> dict[str, str | None]:
    title = _text(entry, "title") or _text(entry, "link") or "Untitled feed entry"
    link = _text(entry, "link")
    body = _text(entry, "summary") or _entry_content(entry)
    return {
        "id": _text(entry, "id") or link,
        "title": title,
        "link": link,
        "body": body,
        "published_at": _text(entry, "published") or _text(entry, "updated"),
        "author": _text(entry, "author"),
    }


def _json_entry(entry: dict[str, Any]) -> dict[str, str | None]:
    link = _clean(entry.get("url") or entry.get("external_url"))
    title = _clean(entry.get("title")) or link or "Untitled feed entry"
    body = _clean(
        entry.get("summary")
        or entry.get("content_text")
        or _html_to_text(_clean(entry.get("content_html")))
    )
    return {
        "id": _clean(entry.get("id")) or link,
        "title": title,
        "link": link,
        "body": body,
        "published_at": _clean(entry.get("date_published") or entry.get("date_modified")),
        "author": _json_author(entry.get("author") or entry.get("authors")),
    }


def _append_entry(
    *,
    markdown_lines: list[str],
    elements: list[ExtractedElement],
    links: list[ExtractedLink],
    item: dict[str, str | None],
) -> None:
    title = item["title"] or "Untitled feed entry"
    body = item["body"]
    metadata = {
        "source": "web_feed",
        "entry_id": item["id"],
        "published_at": item["published_at"],
        "author": item["author"],
        "link": item["link"],
    }
    elements.append(
        ExtractedElement(
            element_id=f"feed-{len(elements)}",
            element_index=len(elements),
            element_type="Title",
            text=title,
            section_path=(title,),
            metadata={**metadata, "heading_level": 2},
        )
    )
    markdown_lines.extend([f"## {title}", ""])
    if body:
        body = body[:MAX_ENTRY_TEXT_CHARS]
        elements.append(
            ExtractedElement(
                element_id=f"feed-{len(elements)}",
                element_index=len(elements),
                element_type="NarrativeText",
                text=body,
                section_path=(title,),
                metadata=metadata,
            )
        )
        markdown_lines.extend([body, ""])
    if item["link"]:
        links.append(ExtractedLink(href=item["link"], anchor_text=title, rel="feed-entry"))


def _page_from_parts(
    *,
    title: str | None,
    description: str | None,
    canonical_url: str | None,
    markdown_lines: list[str],
    elements: list[ExtractedElement],
    links: list[ExtractedLink],
) -> ExtractedPage:
    markdown = strip_nul_text("\n".join(markdown_lines).strip())
    text = strip_nul_text("\n".join(element.text for element in elements if element.text))
    return ExtractedPage(
        title=title,
        description=description,
        canonical_url=canonical_url,
        text=text,
        markdown=markdown,
        links=tuple(links),
        structured_elements=tuple(elements),
    )


def _feed_header_elements(
    *,
    feed_title: str | None,
    feed_description: str | None,
) -> list[ExtractedElement]:
    elements: list[ExtractedElement] = []
    if feed_title:
        elements.append(
            ExtractedElement(
                element_id="feed-0",
                element_index=0,
                element_type="Title",
                text=feed_title,
                metadata={"source": "web_feed", "heading_level": 1},
            )
        )
    if feed_description:
        elements.append(
            ExtractedElement(
                element_id=f"feed-{len(elements)}",
                element_index=len(elements),
                element_type="NarrativeText",
                text=feed_description,
                metadata={"source": "web_feed"},
            )
        )
    return elements


def _entry_content(entry: Any) -> str | None:
    content = _get(entry, "content")
    if isinstance(content, list) and content:
        first = content[0]
        if isinstance(first, dict):
            return _html_to_text(_clean(first.get("value")))
    return None


def _json_author(value: Any) -> str | None:
    if isinstance(value, dict):
        return _clean(value.get("name") or value.get("url"))
    if isinstance(value, list):
        names = [_json_author(item) for item in value]
        return ", ".join(name for name in names if name) or None
    return _clean(value)


def _text(mapping: Any, key: str) -> str | None:
    return _clean(_get(mapping, key))


def _get(mapping: Any, key: str) -> Any:
    if hasattr(mapping, "get"):
        return mapping.get(key)
    return getattr(mapping, key, None)


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = strip_nul_text(" ".join(str(value).split()))
    return cleaned or None


def _html_to_text(value: str | None) -> str | None:
    if not value:
        return None
    if "<" not in value and ">" not in value:
        return value
    return _clean(BeautifulSoup(value, "lxml").get_text(" ", strip=True))


def _looks_like_feed(content: bytes, content_type: str | None) -> bool:
    if looks_feed_content_type(content_type):
        return True
    prefix = content[:512].lstrip().lower()
    return (
        prefix.startswith(b"<rss")
        or prefix.startswith(b"<feed")
        or prefix.startswith(b"<?xml")
        or _looks_json_feed(content, content_type)
    )


def _looks_json_feed(content: bytes, content_type: str | None) -> bool:
    lowered = (content_type or "").lower()
    if "feed+json" in lowered:
        return True
    prefix = content[:2048].lstrip()
    return prefix.startswith(b"{") and b'"items"' in prefix and b'"version"' in prefix


__all__ = ["extract_feed", "looks_feed_content_type"]
