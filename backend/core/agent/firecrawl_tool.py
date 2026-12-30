"""Agent tools that let the loop drive Firecrawl in-process.

The Firecrawl connector (``backend.core.connectors.sources.firecrawl``) is
built for scheduled connector-sync ingestion: a static pipeline node seeds a
list of URLs/queries and materializes a DataTable. That shape cannot support an
*iterative* agent — search, judge the results, map the promising site, scrape
the contact page, refine, repeat — because the agent never gets results back
mid-turn.

These tools expose Firecrawl's ``map`` / ``scrape`` / ``extract``
operations as read-only agent tools that return synchronously, so the agent can
decide its next call from what came back. They reuse the connector's own request
functions (retries, error handling, row shaping) via a lightweight source
object that carries just the attributes those functions read -- no seed config,
no DataTable, no worker. Self-hosted Firecrawl needs no key (base URL only);
``LODGE_FIRECRAWL_API_KEY`` is honored if a hosted key is ever configured.
"""

from __future__ import annotations

import asyncio
import os
import time
from datetime import datetime, timezone
from typing import Any

import httpx
from lodge_egress import EgressError, fetch_public_url, is_public_http_url

from backend.core.agent.contracts import Tool
from backend.core.agent.firecrawl_extract_tool import FirecrawlExtractTool as FirecrawlExtractTool
from backend.core.agent.firecrawl_runtime import (
    AgentFirecrawlSource,
    firecrawl_base_url,
    unreachable_error,
)
from backend.core.connectors.sources.firecrawl.request_operations import (
    map_one,
    scrape_one,
)
from backend.core.connectors.sources.web_pages.fetch import (
    NativeFetchError,
    NativePage,
    native_row,
)
from backend.core.web_search import RESEARCH_USER_AGENT
from backend.modules.web_corpus.extract import whole_page_markdown

# Bound how many rows a single map returns to the agent, independent of the
# provider's own limit, so one call stays a readable, decision-sized batch.
_MAX_MAP_URLS = 60
_DIRECT_FETCH_TIMEOUT_SECONDS = 20.0
_DIRECT_FETCH_HEADERS = {
    "User-Agent": RESEARCH_USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5",
}


def firecrawl_agent_tools_enabled() -> bool:
    """Whether to expose the Firecrawl agent tools.

    An explicitly configured endpoint enables the tools. Operators can still
    disable them with ``LODGE_FIRECRAWL_ENABLED=false``. Requiring both values
    made a valid crawler configuration silently disappear from agent runs.
    """
    enabled = os.getenv("LODGE_FIRECRAWL_ENABLED")
    if enabled is not None:
        return enabled.strip().lower() in {"1", "true", "yes", "on"}
    return bool((os.getenv("LODGE_FIRECRAWL_DEFAULT_BASE_URL") or "").strip())


_firecrawl_base_url = firecrawl_base_url


class FirecrawlMapTool(Tool):
    """List the URLs on a site (e.g. find the staff/contact page)."""

    def is_read_only(self) -> bool:
        return True

    def search_hint(self) -> str | None:
        return "site map urls firecrawl"

    def name(self) -> str:
        return "firecrawl_map"

    def schema(self) -> dict:
        return {
            "name": "firecrawl_map",
            "description": (
                "Map a website: return the URLs Firecrawl finds under it. Use "
                "after web_search to locate a specific page on a candidate site "
                "(e.g. staff, contact, or clergy directory) before scraping. "
                "Optionally filter with 'search'. Read-only."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "The site root to map (e.g. https://example-parish.org).",
                    },
                    "search": {
                        "type": "string",
                        "description": (
                            "Optional term to filter the mapped URLs "
                            "(e.g. 'staff', 'contact', 'clergy')."
                        ),
                    },
                },
                "required": ["url"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        url = str(tool_input.get("url") or "").strip()
        if not url:
            return {"status": "error", "error": "url is required"}
        search = str(tool_input.get("search") or "").strip() or None
        # Cap Firecrawl's own map limit to what we return, rather than letting
        # it enumerate up to the 5000-URL default and discarding the rest.
        source = AgentFirecrawlSource.build(_map_search=search, _map_limit=_MAX_MAP_URLS)
        try:
            async with source.client() as client:
                rows = await map_one(source, client, url)
        except httpx.HTTPError as exc:
            return unreachable_error(exc)
        # map_one rows carry the discovered URL under ``found_url``.
        urls = [
            row.get("found_url")
            for row in rows
            if row.get("status") == "ok" and row.get("found_url")
        ][:_MAX_MAP_URLS]
        return {"status": "ok", "site": url, "count": len(urls), "urls": urls}


class FirecrawlScrapeTool(Tool):
    """Fetch one page's main content as markdown."""

    def is_read_only(self) -> bool:
        return True

    def search_hint(self) -> str | None:
        return "read open fetch public web page website url scrape content firecrawl"

    def name(self) -> str:
        return "firecrawl_scrape"

    def schema(self) -> dict:
        return {
            "name": "firecrawl_scrape",
            "description": (
                "Read one public web page: the whole page as markdown, with its links and "
                "pictures in place. It includes menus and cards; you decide what "
                "matters. Always available; it needs no key or crawler. Use "
                "only for a promising page found via web_search/map or an already "
                "known official URL. Preserve the URL as evidence for accepted "
                "claims. Returns the complete page content without silent "
                "truncation. Lodge reads plain pages directly and sends pages that "
                "need JavaScript, PDFs, or blocked pages to the crawler; "
                "retrieval_method says which was used. Read-only research; "
                "accepted facts still belong in governed project data."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "The page URL to scrape.",
                    }
                },
                "required": ["url"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        url = str(tool_input.get("url") or "").strip()
        if not url:
            return {"status": "error", "error": "url is required"}
        if not await asyncio.to_thread(is_public_http_url, url):
            return {
                "status": "error",
                "url": url,
                "error": "url does not name a public http(s) host",
            }
        direct = await _direct_page(url)
        if isinstance(direct, dict):
            return direct
        if not firecrawl_agent_tools_enabled():
            return {
                "status": "error",
                "url": url,
                "error": f"direct fetch: {direct}; no crawler is set up to render it",
            }
        source = AgentFirecrawlSource.build()
        try:
            async with source.client() as client:
                row = await scrape_one(source, client, url)
        except httpx.HTTPError as exc:
            crawler_error = unreachable_error(exc)["error"]
        else:
            if row.get("status") == "ok":
                return {
                    "status": "ok",
                    "url": url,
                    "title": row.get("title"),
                    "markdown": row.get("markdown"),
                    "retrieval_method": "firecrawl",
                    "direct_fetch_error": direct,
                    "retrieved_at": datetime.now(timezone.utc).isoformat(),
                }
            crawler_error = str(row.get("error") or "failed")
        return {
            "status": "error",
            "url": url,
            "error": f"direct fetch: {direct}; crawler: {crawler_error}",
        }


async def _direct_page(url: str) -> dict[str, Any] | str:
    """The page read straight from its host, or why only the crawler can read it.

    Most public pages are server-rendered HTML that needs no crawler, so this is
    tried first: it is faster and keeps research working while the crawler is
    unreachable. Shaping and the JavaScript-shell check are the web_pages
    connector's, so both paths agree on what counts as a real page.
    """
    started = time.monotonic()
    try:
        body, content_type = await fetch_public_url(
            url,
            timeout_seconds=_DIRECT_FETCH_TIMEOUT_SECONDS,
            headers=_DIRECT_FETCH_HEADERS,
        )
        row = native_row(
            NativePage(
                requested_url=url,
                final_url=url,
                status_code=200,
                content_type=content_type or "application/octet-stream",
                body=body,
                etag=None,
                last_modified=None,
                duration_ms=round((time.monotonic() - started) * 1000),
            ),
            input_metadata=None,
        )
    except (EgressError, NativeFetchError, httpx.HTTPError) as exc:
        reason = str(exc) or type(exc).__name__
        if getattr(exc, "fallback_reason", None) != "javascript_shell":
            return reason
        if firecrawl_agent_tools_enabled():
            return reason
        # Nothing here can render it, so the reader sees what arrived and judges.
        return {
            "status": "ok",
            "url": url,
            "markdown": whole_page_markdown(body, base_url=url),
            "note": "This page may fill in its content with JavaScript, which was not run.",
            "retrieval_method": "direct_fetch",
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
        }
    return {
        "status": "ok",
        "url": url,
        "title": row["title"],
        "markdown": whole_page_markdown(body, base_url=url) if row["html"] else row["markdown"],
        "retrieval_method": "direct_fetch",
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
    }
