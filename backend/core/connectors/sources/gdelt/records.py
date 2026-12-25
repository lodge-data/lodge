"""GDELT article row normalization."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional


def _stringify(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return str(value)


def _gdelt_seendate_to_iso(value: Any) -> Optional[str]:
    if not isinstance(value, str) or len(value) != 16 or "T" not in value:
        return None
    try:
        dt = datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return dt.isoformat()


def _row_from_article(
    *,
    query: str,
    article: dict[str, Any],
    synced_at: str,
) -> Optional[dict[str, Any]]:
    url = article.get("url")
    if not isinstance(url, str) or not url:
        return None
    seendate = _stringify(article.get("seendate"))
    return {
        "query": query,
        "url": url,
        "url_mobile": _stringify(article.get("url_mobile")),
        "title": _stringify(article.get("title")),
        "seendate": seendate,
        "seendate_iso": _gdelt_seendate_to_iso(seendate),
        "domain": _stringify(article.get("domain")),
        "language": _stringify(article.get("language")),
        "source_country": _stringify(article.get("sourcecountry")),
        "social_image": _stringify(article.get("socialimage")),
        "synced_at": synced_at,
    }
