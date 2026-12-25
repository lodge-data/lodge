"""Feedparser row projection helpers for RSS / Atom connectors."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from time import struct_time
from typing import Any, Optional


def _struct_time_to_iso(value: Any) -> Optional[str]:
    """Convert a feedparser ``time.struct_time`` assumed UTC to ISO 8601."""

    if not isinstance(value, struct_time):
        return None
    try:
        dt = datetime(*value[:6], tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None
    return dt.isoformat()


def _stringify(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return str(value)


def _build_entry_id(entry: Any, link: Optional[str], title: Optional[str]) -> str:
    """Derive a stable per-entry identifier: ``<guid>`` -> link -> SHA-1."""

    raw_id = getattr(entry, "id", None)
    if raw_id is None and hasattr(entry, "get"):
        raw_id = entry.get("id")
    if isinstance(raw_id, str) and raw_id.strip():
        return raw_id.strip()
    if link:
        return link
    fingerprint = (title or "") + "|" + (getattr(entry, "published", "") or "")
    return (
        "sha1:"
        + hashlib.sha1(
            fingerprint.encode("utf-8"),
            usedforsecurity=False,
        ).hexdigest()
    )


def _extract_content(entry: Any) -> tuple[Optional[str], Optional[str]]:
    """Return (content, content_type) for a feedparser entry."""

    content_field = getattr(entry, "content", None)
    if isinstance(content_field, list) and content_field:
        first = content_field[0]
        if isinstance(first, dict):
            value = first.get("value")
            ctype = first.get("type") or "text/html"
            if isinstance(value, str) and value.strip():
                return value, str(ctype)
    return None, None


def _extract_tags(entry: Any) -> Optional[str]:
    """Comma-join feedparser ``entry.tags`` terms, or None when empty."""

    tags = getattr(entry, "tags", None) or []
    if not isinstance(tags, list):
        return None
    terms: list[str] = []
    for tag in tags:
        term = tag.get("term") if isinstance(tag, dict) else None
        if isinstance(term, str) and term.strip():
            terms.append(term.strip())
    return ", ".join(terms) if terms else None


def _extract_enclosure(entry: Any) -> tuple[Optional[str], Optional[str]]:
    """Return (url, mime) of the first enclosure (entry or rel=enclosure link)."""

    enclosures = getattr(entry, "enclosures", None) or []
    if isinstance(enclosures, list) and enclosures:
        first = enclosures[0]
        if isinstance(first, dict):
            url = first.get("href") or first.get("url")
            mime = first.get("type")
            if isinstance(url, str) and url.strip():
                return url.strip(), str(mime) if mime else None
    links = getattr(entry, "links", None) or []
    if isinstance(links, list):
        for link in links:
            if not isinstance(link, dict):
                continue
            if link.get("rel") == "enclosure":
                url = link.get("href") or link.get("url")
                mime = link.get("type")
                if isinstance(url, str) and url.strip():
                    return url.strip(), str(mime) if mime else None
    return None, None


def _row_from_entry(
    *,
    feed_url: str,
    feed_title: Optional[str],
    entry: Any,
    fetched_at: str,
) -> dict[str, Any]:
    """Project a feedparser entry into the DataTable row shape."""

    link = _stringify(getattr(entry, "link", None))
    title = _stringify(getattr(entry, "title", None))
    entry_id = _build_entry_id(entry, link, title)
    published_at = _struct_time_to_iso(getattr(entry, "published_parsed", None))
    # feedparser falls back from `updated_parsed` to `published_parsed`
    # when `<updated>` is missing AND warns about a future removal of
    # that fallback. Gate on the raw `updated` string field so we only
    # read `updated_parsed` when the feed actually carries an update
    # timestamp.
    updated_at = (
        _struct_time_to_iso(getattr(entry, "updated_parsed", None))
        if getattr(entry, "updated", None)
        else None
    )
    author = _stringify(getattr(entry, "author", None))
    summary = _stringify(getattr(entry, "summary", None))
    content, content_type = _extract_content(entry)
    tags = _extract_tags(entry)
    enclosure_url, enclosure_type = _extract_enclosure(entry)
    return {
        "feed_url": feed_url,
        "feed_title": feed_title,
        "entry_id": entry_id,
        "title": title,
        "link": link,
        "published_at": published_at,
        "updated_at": updated_at,
        "author": author,
        "summary": summary,
        "content": content,
        "content_type": content_type,
        "tags": tags,
        "enclosure_url": enclosure_url,
        "enclosure_type": enclosure_type,
        "fetched_at": fetched_at,
    }
