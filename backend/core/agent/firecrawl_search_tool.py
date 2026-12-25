"""Read-only public-web discovery through Lodge's configured Firecrawl service."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx

from backend.core.agent.contracts import Tool
from backend.core.agent.firecrawl_runtime import (
    AgentFirecrawlSource,
    unreachable_error,
)
from backend.core.connectors.sources.firecrawl.request_operations import search_one

DEFAULT_SEARCH_RESULTS = 10
MAX_SEARCH_RESULTS = 15


class FirecrawlSearchTool(Tool):
    """Discover ranked URLs before the agent opens candidate sources."""

    def is_read_only(self) -> bool:
        return True

    def search_hint(self) -> str | None:
        return "search public web firecrawl discovery find sources"

    def name(self) -> str:
        return "firecrawl_search"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Search the public web through the configured Firecrawl service and "
                "return ranked candidate URLs and snippets. Use this when web_search "
                "is unavailable, throttled, or returns weak leads. Snippets are discovery "
                "leads only; open promising URLs with firecrawl_scrape or "
                "firecrawl_extract before accepting claims. Read-only."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The public-web discovery query.",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_SEARCH_RESULTS,
                        "description": (
                            f"Maximum ranked results (default {DEFAULT_SEARCH_RESULTS}, "
                            f"capped at {MAX_SEARCH_RESULTS})."
                        ),
                    },
                },
                "required": ["query"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        query = str(tool_input.get("query") or "").strip()
        if not query:
            return {"status": "error", "error": "query is required"}
        if len(query) > 1_000:
            return {"status": "error", "error": "query cannot exceed 1000 characters"}
        try:
            limit = max(
                1,
                min(
                    int(tool_input.get("limit") or DEFAULT_SEARCH_RESULTS),
                    MAX_SEARCH_RESULTS,
                ),
            )
        except (TypeError, ValueError):
            return {"status": "error", "error": "limit must be an integer"}

        source = AgentFirecrawlSource.build(
            _search_limit=limit,
            _scrape_search_results=False,
        )
        try:
            async with source.client() as client:
                rows = await search_one(source, client, query)
        except httpx.HTTPError as exc:
            return unreachable_error(exc)

        failed = next((row for row in rows if row.get("status") == "error"), None)
        if failed is not None:
            return {
                "status": "error",
                "provider": "firecrawl",
                "query": query,
                "error": failed.get("error") or "Firecrawl search failed",
            }

        results = [
            {
                "rank": row.get("rank"),
                "url": row.get("url"),
                "title": row.get("title"),
                "description": row.get("description"),
            }
            for row in rows
            if row.get("status") == "ok"
            and isinstance(row.get("url"), str)
            and str(row.get("url")).startswith(("http://", "https://"))
        ][:limit]
        retrieved_at = next(
            (str(row["fetched_at"]) for row in rows if row.get("fetched_at")),
            datetime.now(timezone.utc).isoformat(),
        )
        return {
            "status": "ok",
            "provider": "firecrawl",
            "query": query,
            "retrieved_at": retrieved_at,
            "count": len(results),
            "results": results,
        }


__all__ = ["FirecrawlSearchTool"]
