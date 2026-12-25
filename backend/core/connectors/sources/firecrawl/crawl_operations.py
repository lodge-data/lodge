"""Crawl request and polling handlers for Firecrawl."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urljoin, urlsplit

import httpx

from backend.core.connectors.sources.errors import truncate_error_message
from backend.core.connectors.sources.firecrawl.config import (
    _CRAWL_ENDPOINT,
    _effective_crawl_max_depth,
    _safe_error,
    _short_item,
)
from backend.core.connectors.sources.http_retry import async_httpx_request_with_retries


def _resolve_pagination_url(base_url: str, next_url: str) -> str | None:
    try:
        base = urlsplit(base_url)
        resolved = urlsplit(urljoin(f"{base_url}/", next_url))
    except ValueError:
        return None
    if not base.scheme or not base.netloc:
        return None
    if resolved.scheme != base.scheme or resolved.netloc != base.netloc:
        return None
    return resolved.geturl()


async def crawl_one(
    source: Any, client: httpx.AsyncClient, source_url: str
) -> list[dict[str, Any]]:
    """POST one URL to /v1/crawl, poll until done or timeout.

    Returns one row per crawled page. When the configured wait cap
    is hit before the crawl completes, completed pages still
    materialize and a ``status="partial"`` row is appended with
    the Firecrawl crawl id so the operator can fetch the remainder
    manually or wait for the next sync.
    """
    effective_max_depth = _effective_crawl_max_depth(source._crawl_max_depth, source_url)
    payload: dict[str, Any] = {
        "url": source_url,
        "limit": source._crawl_limit,
        "maxDepth": effective_max_depth,
        "allowExternalLinks": source._crawl_allow_external_links,
        "scrapeOptions": {
            "formats": list(source._formats),
            "onlyMainContent": source._only_main_content,
        },
    }
    endpoint = f"{source._base_url}{_CRAWL_ENDPOINT}"
    fetched_at = datetime.now(timezone.utc).isoformat()
    source._emit_progress(
        phase="firecrawl_crawl_submit",
        phase_label="Firecrawl crawl",
        message=f"Submitting crawl for {_short_item(source_url)}",
        current=0,
        total=source._crawl_limit,
        completed_pages=0,
        max_depth=effective_max_depth,
    )
    base_error_row: dict[str, Any] = {
        "crawl_source_url": source_url,
        "url": f"firecrawl-crawl-error:{source_url}",
        "fetched_at": fetched_at,
        "status": "error",
        "error": None,
        "title": None,
        "description": None,
        "markdown": None,
        "status_code": None,
        "crawl_id": None,
        "completed_pages": None,
    }

    try:
        resp = await async_httpx_request_with_retries(client, "POST", endpoint, json=payload)
    except httpx.HTTPError:
        raise

    if resp.status_code in (401, 403):
        resp.raise_for_status()

    if resp.status_code >= 400:
        err = dict(base_error_row)
        err["error"] = _safe_error(f"Firecrawl HTTP {resp.status_code}: {resp.text[:200]}")
        return [err]

    submit_body: dict[str, Any] = resp.json() if resp.content else {}
    if not submit_body.get("success", False):
        err = dict(base_error_row)
        err["error"] = _safe_error(
            str(submit_body.get("error") or "Firecrawl returned success=false on submit")
        )
        return [err]
    crawl_id = submit_body.get("id")
    if not isinstance(crawl_id, str) or not crawl_id:
        err = dict(base_error_row)
        err["error"] = _safe_error("Firecrawl submit response missing crawl id")
        return [err]

    deadline = asyncio.get_event_loop().time() + source._crawl_max_wait_seconds
    status_endpoint = f"{source._base_url}{_CRAWL_ENDPOINT}/{crawl_id}"
    source._emit_progress(
        phase="firecrawl_crawl_poll",
        phase_label="Firecrawl crawl",
        message=f"Crawl {crawl_id} submitted; waiting for pages",
        current=0,
        total=source._crawl_limit,
        completed_pages=0,
        crawl_id=crawl_id,
    )

    final_body: Optional[dict[str, Any]] = None
    last_seen_completed = 0
    partial_due_to_timeout = False
    last_reported_completed = -1
    last_reported_status: Any = object()
    poll_count = 0
    while True:
        poll_count += 1
        try:
            status_resp = await async_httpx_request_with_retries(client, "GET", status_endpoint)
        except httpx.HTTPError as exc:
            err = dict(base_error_row)
            err["crawl_id"] = crawl_id
            err["completed_pages"] = last_seen_completed
            err["status"] = "partial"
            err["url"] = f"firecrawl-crawl-partial:{crawl_id}"
            err["error"] = truncate_error_message(exc)
            return [err]

        if status_resp.status_code in (401, 403):
            status_resp.raise_for_status()
        if status_resp.status_code >= 400:
            err = dict(base_error_row)
            err["crawl_id"] = crawl_id
            err["completed_pages"] = last_seen_completed
            err["status"] = "partial"
            err["url"] = f"firecrawl-crawl-partial:{crawl_id}"
            err["error"] = _safe_error(
                f"Firecrawl HTTP {status_resp.status_code} polling crawl "
                f"{crawl_id}: {status_resp.text[:200]}"
            )
            return [err]

        status_body: dict[str, Any] = status_resp.json() if status_resp.content else {}
        status_str = status_body.get("status")
        completed = status_body.get("completed")
        if isinstance(completed, int):
            last_seen_completed = completed

        if (
            poll_count == 1
            or last_seen_completed != last_reported_completed
            or status_str != last_reported_status
        ):
            last_reported_completed = last_seen_completed
            last_reported_status = status_str
            status_label = status_str if isinstance(status_str, str) else "polling"
            source._emit_progress(
                phase="firecrawl_crawl_poll",
                phase_label="Firecrawl crawl",
                message=(
                    f"Crawl {crawl_id} {status_label}; {last_seen_completed} page(s) completed"
                ),
                current=last_seen_completed,
                total=source._crawl_limit,
                completed_pages=last_seen_completed,
                crawl_id=crawl_id,
                poll_count=poll_count,
                status=status_label,
            )

        if status_str in ("completed", "failed"):
            final_body = status_body
            break
        if status_str not in ("scraping", "queued", "processing", None):
            err = dict(base_error_row)
            err["crawl_id"] = crawl_id
            err["completed_pages"] = last_seen_completed
            err["error"] = _safe_error(f"Unexpected crawl status {status_str!r} for {crawl_id}")
            return [err]

        if asyncio.get_event_loop().time() >= deadline:
            partial_due_to_timeout = True
            final_body = status_body
            break

        await asyncio.sleep(source._crawl_poll_interval_seconds)

    rows: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    body_for_pagination: Optional[dict[str, Any]] = final_body
    source._emit_progress(
        phase="firecrawl_crawl_fetch",
        phase_label="Firecrawl crawl",
        message=f"Fetching completed pages for crawl {crawl_id}",
        current=last_seen_completed,
        total=source._crawl_limit,
        completed_pages=last_seen_completed,
        crawl_id=crawl_id,
    )

    while body_for_pagination is not None:
        data = body_for_pagination.get("data") or []
        if isinstance(data, list):
            for page in data:
                page_rows = source._crawl_page_to_rows(
                    source_url=source_url,
                    crawl_id=crawl_id,
                    page=page,
                    seen_urls=seen_urls,
                )
                rows.extend(page_rows)

        next_url = body_for_pagination.get("next")
        if not isinstance(next_url, str) or not next_url:
            break
        pagination_url = _resolve_pagination_url(source._base_url, next_url)
        if pagination_url is None:
            rows.append(
                {
                    **base_error_row,
                    "crawl_id": crawl_id,
                    "completed_pages": last_seen_completed,
                    "status": "partial",
                    "url": f"firecrawl-crawl-partial:{crawl_id}",
                    "error": _safe_error(
                        "Firecrawl pagination next URL was outside configured Firecrawl origin."
                    ),
                }
            )
            break
        try:
            next_resp = await async_httpx_request_with_retries(client, "GET", pagination_url)
            next_resp.raise_for_status()
            body_for_pagination = next_resp.json() if next_resp.content else None
        except httpx.HTTPError as exc:
            rows.append(
                {
                    **base_error_row,
                    "crawl_id": crawl_id,
                    "completed_pages": last_seen_completed,
                    "status": "partial",
                    "url": f"firecrawl-crawl-partial:{crawl_id}",
                    "error": _safe_error(f"Pagination failed for {crawl_id}: {exc}"),
                }
            )
            break

    if final_body is not None and final_body.get("status") == "failed":
        rows.append(
            {
                **base_error_row,
                "crawl_id": crawl_id,
                "completed_pages": last_seen_completed,
                "error": _safe_error(str(final_body.get("error") or "Firecrawl crawl failed")),
            }
        )
        return rows
    if partial_due_to_timeout:
        rows.append(
            {
                **base_error_row,
                "crawl_id": crawl_id,
                "completed_pages": last_seen_completed,
                "status": "partial",
                "url": f"firecrawl-crawl-partial:{crawl_id}",
                "error": _safe_error(
                    f"Crawl {crawl_id} did not finish within "
                    f"{source._crawl_max_wait_seconds}s "
                    f"(completed={last_seen_completed})"
                ),
            }
        )
    if not rows:
        return [
            {
                **base_error_row,
                "crawl_id": crawl_id,
                "completed_pages": last_seen_completed,
                "status": "empty",
                "url": f"firecrawl-crawl-empty:{crawl_id}",
                "error": None,
            }
        ]
    source._emit_progress(
        phase="firecrawl_crawl_fetch",
        phase_label="Firecrawl crawl",
        message=f"Crawl {crawl_id} produced {len(rows)} row(s)",
        current=len(rows),
        total=max(source._crawl_limit, len(rows)),
        completed_pages=last_seen_completed,
        rows_emitted=len(rows),
        crawl_id=crawl_id,
    )
    return rows


def crawl_page_to_rows(
    *,
    source_url: str,
    crawl_id: str,
    page: Any,
    seen_urls: set[str],
) -> list[dict[str, Any]]:
    """Normalize one page from a /v1/crawl/{id} ``data`` array into a row."""
    if not isinstance(page, dict):
        return []
    metadata = page.get("metadata") or {}
    url = metadata.get("sourceURL") or metadata.get("url") or page.get("url")
    if not isinstance(url, str) or not url:
        return []
    if url in seen_urls:
        return []
    seen_urls.add(url)
    status_code = metadata.get("statusCode")
    row = {
        "crawl_source_url": source_url,
        "url": url,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "status": "ok",
        "error": None,
        "title": metadata.get("title"),
        "description": metadata.get("description"),
        "markdown": page.get("markdown"),
        "status_code": status_code if isinstance(status_code, int) else None,
        "crawl_id": crawl_id,
        "completed_pages": None,
    }
    return [row]
