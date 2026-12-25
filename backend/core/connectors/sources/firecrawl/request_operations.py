"""Scrape, search, and map request handlers for Firecrawl."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Final

import httpx

from backend.core.connectors.sources.firecrawl.config import (
    _MAP_ENDPOINT,
    _SCRAPE_ENDPOINT,
    _SEARCH_ENDPOINT,
    _safe_error,
)
from backend.core.connectors.sources.http_retry import (
    DEFAULT_TRANSIENT_HTTP_STATUS_CODES,
    DEFAULT_TRANSIENT_HTTPX_EXCEPTIONS,
    async_httpx_request_with_retries,
)
from backend.core.io.http_body import (
    AsyncBoundedBodyTransport,
    BodyTooLargeError,
    BoundedBodyTransport,
)

# Firecrawl paginates crawl status pages past 10 MB; 64 MiB covers that and a
# single scrape carrying markdown, html and rawHtml of a very large page.
FIRECRAWL_MAX_RESPONSE_BYTES: Final = 64 * 1024 * 1024
# A connection check reads only the status of a health or root URL.
FIRECRAWL_CHECK_MAX_RESPONSE_BYTES: Final = 1024 * 1024


def firecrawl_async_transport(*, max_connections: int) -> AsyncBoundedBodyTransport:
    """The transport for a sync's Firecrawl client: pooled, and capped on decoded bytes.

    A client given ``transport=`` ignores its own ``limits``, so the pool size
    lives on the inner transport here.
    """
    pool = httpx.Limits(
        max_connections=max_connections,
        max_keepalive_connections=max_connections,
    )
    return AsyncBoundedBodyTransport(
        FIRECRAWL_MAX_RESPONSE_BYTES, httpx.AsyncHTTPTransport(limits=pool)
    )


def firecrawl_check_transport() -> BoundedBodyTransport:
    """The transport for a Firecrawl connection check, capped at a small body."""
    return BoundedBodyTransport(FIRECRAWL_CHECK_MAX_RESPONSE_BYTES)


async def scrape_one(source: Any, client: httpx.AsyncClient, url: str) -> dict[str, Any]:
    """POST one URL to /v1/scrape and return a normalized row."""
    payload: dict[str, Any] = {
        "url": url,
        "formats": list(source._formats),
        "onlyMainContent": source._only_main_content,
    }
    endpoint = f"{source._base_url}{_SCRAPE_ENDPOINT}"
    fetched_at = datetime.now(timezone.utc).isoformat()
    row: dict[str, Any] = {
        "url": url,
        "fetched_at": fetched_at,
        "status": "ok",
        "error": None,
        "title": None,
        "description": None,
        "language": None,
        "status_code": None,
        "markdown": None,
        "html": None,
        "raw_html": None,
        "links": None,
        "screenshot": None,
    }
    try:
        resp = await async_httpx_request_with_retries(
            client,
            "POST",
            endpoint,
            json=payload,
            retry_status_codes=DEFAULT_TRANSIENT_HTTP_STATUS_CODES,
            retry_exceptions=DEFAULT_TRANSIENT_HTTPX_EXCEPTIONS,
        )
    except DEFAULT_TRANSIENT_HTTPX_EXCEPTIONS as exc:
        row["status"] = "error"
        row["error"] = _safe_error(
            f"Firecrawl request failed after bounded retries: {type(exc).__name__}: {exc}"
        )
        return row
    except BodyTooLargeError as exc:
        row["status"] = "error"
        row["error"] = _safe_error(f"Firecrawl response refused: {exc}")
        return row

    if resp.status_code in (401, 403):
        resp.raise_for_status()

    if resp.status_code >= 400:
        row["status"] = "error"
        row["status_code"] = resp.status_code
        row["error"] = _safe_error(f"Firecrawl HTTP {resp.status_code}: {resp.text[:200]}")
        return row

    try:
        body: dict[str, Any] = resp.json() if resp.content else {}
    except ValueError as exc:
        row["status"] = "error"
        row["status_code"] = resp.status_code
        row["error"] = _safe_error(f"Firecrawl returned invalid JSON: {exc}")
        return row
    if not body.get("success", False):
        row["status"] = "error"
        row["error"] = _safe_error(str(body.get("error") or "Firecrawl returned success=false"))
        return row

    data = body.get("data") or {}
    metadata = data.get("metadata") or {}
    row["title"] = metadata.get("title")
    row["description"] = metadata.get("description")
    row["language"] = metadata.get("language")
    sc = metadata.get("statusCode")
    if isinstance(sc, int):
        row["status_code"] = sc
    if "markdown" in source._formats:
        row["markdown"] = data.get("markdown")
    if "html" in source._formats:
        row["html"] = data.get("html")
    if "rawHtml" in source._formats:
        row["raw_html"] = data.get("rawHtml")
    if "links" in source._formats:
        links = data.get("links")
        row["links"] = "\n".join(links) if isinstance(links, list) else None
    if "screenshot" in source._formats:
        row["screenshot"] = data.get("screenshot")
    return row


async def search_one(source: Any, client: httpx.AsyncClient, query: str) -> list[dict[str, Any]]:
    """POST one query to /v1/search; one row per ranked result."""
    payload: dict[str, Any] = {
        "query": query,
        "limit": source._search_limit,
        "lang": source._search_lang,
        "country": source._search_country,
    }
    if source._scrape_search_results:
        payload["scrapeOptions"] = {
            "formats": list(source._formats),
            "onlyMainContent": source._only_main_content,
        }
    endpoint = f"{source._base_url}{_SEARCH_ENDPOINT}"
    fetched_at = datetime.now(timezone.utc).isoformat()
    base_row: dict[str, Any] = {
        "query": query,
        "rank": None,
        "url": None,
        "fetched_at": fetched_at,
        "status": "ok",
        "error": None,
        "title": None,
        "description": None,
        "markdown": None,
    }

    try:
        resp = await async_httpx_request_with_retries(client, "POST", endpoint, json=payload)
    except httpx.HTTPError:
        raise

    if resp.status_code in (401, 403):
        resp.raise_for_status()

    if resp.status_code >= 400:
        err = dict(base_row)
        err["status"] = "error"
        err["url"] = f"firecrawl-search-error:{query}"
        err["error"] = _safe_error(f"Firecrawl HTTP {resp.status_code}: {resp.text[:200]}")
        return [err]

    body: dict[str, Any] = resp.json() if resp.content else {}
    if not body.get("success", False):
        err = dict(base_row)
        err["status"] = "error"
        err["url"] = f"firecrawl-search-error:{query}"
        err["error"] = _safe_error(str(body.get("error") or "Firecrawl returned success=false"))
        return [err]

    data = body.get("data") or []
    if not isinstance(data, list) or not data:
        empty = dict(base_row)
        empty["status"] = "empty"
        empty["url"] = f"firecrawl-search-empty:{query}"
        return [empty]

    rows: list[dict[str, Any]] = []
    for idx, item in enumerate(data, start=1):
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not isinstance(url, str) or not url:
            continue
        row = dict(base_row)
        row["rank"] = idx
        row["url"] = url
        row["title"] = item.get("title")
        row["description"] = item.get("description")
        if source._scrape_search_results:
            row["markdown"] = item.get("markdown")
        rows.append(row)
    if not rows:
        empty = dict(base_row)
        empty["status"] = "empty"
        empty["url"] = f"firecrawl-search-empty:{query}"
        return [empty]
    return rows


async def map_one(source: Any, client: httpx.AsyncClient, source_url: str) -> list[dict[str, Any]]:
    """POST one URL to /v1/map; one row per discovered link."""
    payload: dict[str, Any] = {
        "url": source_url,
        "limit": source._map_limit,
        "includeSubdomains": source._map_include_subdomains,
    }
    if source._map_search is not None:
        payload["search"] = source._map_search
    endpoint = f"{source._base_url}{_MAP_ENDPOINT}"
    fetched_at = datetime.now(timezone.utc).isoformat()
    base_row: dict[str, Any] = {
        "source_url": source_url,
        "found_url": None,
        "fetched_at": fetched_at,
        "status": "ok",
        "error": None,
    }

    try:
        resp = await async_httpx_request_with_retries(client, "POST", endpoint, json=payload)
    except httpx.HTTPError:
        raise

    if resp.status_code in (401, 403):
        resp.raise_for_status()

    if resp.status_code >= 400:
        err = dict(base_row)
        err["status"] = "error"
        err["found_url"] = f"firecrawl-map-error:{source_url}"
        err["error"] = _safe_error(f"Firecrawl HTTP {resp.status_code}: {resp.text[:200]}")
        return [err]

    body: dict[str, Any] = resp.json() if resp.content else {}
    if not body.get("success", False):
        err = dict(base_row)
        err["status"] = "error"
        err["found_url"] = f"firecrawl-map-error:{source_url}"
        err["error"] = _safe_error(str(body.get("error") or "Firecrawl returned success=false"))
        return [err]

    links = body.get("links") or []
    if not isinstance(links, list) or not links:
        empty = dict(base_row)
        empty["status"] = "empty"
        empty["found_url"] = f"firecrawl-map-empty:{source_url}"
        return [empty]

    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for link in links:
        if not isinstance(link, str) or not link.strip() or link in seen:
            continue
        seen.add(link)
        row = dict(base_row)
        row["found_url"] = link.strip()
        rows.append(row)
    if not rows:
        empty = dict(base_row)
        empty["status"] = "empty"
        empty["found_url"] = f"firecrawl-map-empty:{source_url}"
        return [empty]
    return rows
