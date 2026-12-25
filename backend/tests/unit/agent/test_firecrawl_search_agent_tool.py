"""Focused contracts for interactive Firecrawl public-web search."""

from __future__ import annotations

import pytest

import backend.core.agent.firecrawl_search_tool as firecrawl_search
from backend.core.agent.firecrawl_search_tool import FirecrawlSearchTool

pytestmark = pytest.mark.asyncio


async def test_search_shapes_ranked_results_and_bounds_limit(monkeypatch) -> None:
    captured: dict = {}

    async def fake_search(source, client, query):
        captured["query"] = query
        captured["search_limit"] = source._search_limit
        captured["scrape_search_results"] = source._scrape_search_results
        return [
            {
                "status": "ok",
                "rank": 1,
                "url": "https://school.example/athlete",
                "title": "Athlete profile",
                "description": "Roster and results",
                "fetched_at": "2026-08-04T18:00:00+00:00",
            },
            {
                "status": "ok",
                "rank": 2,
                "url": "firecrawl-search-error:query",
                "title": None,
                "description": None,
                "fetched_at": "2026-08-04T18:00:00+00:00",
            },
        ]

    monkeypatch.setattr(firecrawl_search, "search_one", fake_search)
    result = await FirecrawlSearchTool().execute(
        {"query": "  Maren Quillfeather athlete  ", "limit": 99}
    )

    assert captured == {
        "query": "Maren Quillfeather athlete",
        "search_limit": firecrawl_search.MAX_SEARCH_RESULTS,
        "scrape_search_results": False,
    }
    assert result == {
        "status": "ok",
        "provider": "firecrawl",
        "query": "Maren Quillfeather athlete",
        "retrieved_at": "2026-08-04T18:00:00+00:00",
        "count": 1,
        "results": [
            {
                "rank": 1,
                "url": "https://school.example/athlete",
                "title": "Athlete profile",
                "description": "Roster and results",
            }
        ],
    }


async def test_search_returns_empty_success(monkeypatch) -> None:
    async def fake_search(source, client, query):
        return [
            {
                "status": "empty",
                "url": f"firecrawl-search-empty:{query}",
                "fetched_at": "2026-08-04T18:00:00+00:00",
            }
        ]

    monkeypatch.setattr(firecrawl_search, "search_one", fake_search)
    result = await FirecrawlSearchTool().execute({"query": "no result"})

    assert result["status"] == "ok"
    assert result["count"] == 0
    assert result["results"] == []


async def test_search_surfaces_provider_error(monkeypatch) -> None:
    async def fake_search(source, client, query):
        return [{"status": "error", "error": "provider rejected request"}]

    monkeypatch.setattr(firecrawl_search, "search_one", fake_search)
    result = await FirecrawlSearchTool().execute({"query": "athlete"})

    assert result == {
        "status": "error",
        "provider": "firecrawl",
        "query": "athlete",
        "error": "provider rejected request",
    }


@pytest.mark.parametrize(
    ("tool_input", "error"),
    [
        ({}, "query is required"),
        ({"query": "x" * 1_001}, "query cannot exceed 1000 characters"),
        ({"query": "athlete", "limit": "many"}, "limit must be an integer"),
    ],
)
async def test_search_validates_input(tool_input, error) -> None:
    assert await FirecrawlSearchTool().execute(tool_input) == {
        "status": "error",
        "error": error,
    }


async def test_search_tool_is_read_only() -> None:
    tool = FirecrawlSearchTool()

    assert tool.is_read_only() is True
    assert tool.schema()["name"] == tool.name()
