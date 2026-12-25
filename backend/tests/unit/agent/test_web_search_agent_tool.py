from __future__ import annotations

from typing import Any

import pytest

import backend.core.agent.web_search_tool as web_tool
from backend.config import settings
from backend.core.agent.web_search_tool import WebSearchTool
from backend.core.web_search import NewsFeedSearcher, WebSearchProviderError, WebSearchResult
from backend.modules.managed_pipelines.enrichment_providers import (
    EnrichmentAuthError,
    EnrichmentProviderError,
)

pytestmark = pytest.mark.asyncio


class _FakeSearcher:
    def __init__(
        self,
        results: list[WebSearchResult] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.results = results or []
        self.error = error
        self.calls: list[tuple[str, int, str | None]] = []

    def search(
        self, query: str, *, num_results: int, recency: str | None = None
    ) -> list[WebSearchResult]:
        self.calls.append((query, num_results, recency))
        if self.error is not None:
            raise self.error
        return list(self.results)


def _result(url: str = "https://example.com/a", **fields: Any) -> WebSearchResult:
    return WebSearchResult(
        title=fields.pop("title", "A result"),
        url=url,
        snippet=fields.pop("snippet", None),
        source_engine=fields.pop("source_engine", "ddgs"),
        **fields,
    )


def _patch_free(
    monkeypatch: pytest.MonkeyPatch, searcher: Any, captured: list[tuple[Any, bool]] | None = None
) -> None:
    def build(provider: Any, *, news: bool) -> tuple[str, Any]:
        if captured is not None:
            captured.append((provider, news))
        name = provider or settings.web_search_default_provider
        return ("news_feeds" if news and name == "ddgs" else name), searcher

    monkeypatch.setattr(web_tool, "_free_searcher", build)


def _patch_exa(monkeypatch: pytest.MonkeyPatch, searcher: Any) -> list[dict[str, Any]]:
    built: list[dict[str, Any]] = []

    def build(**kwargs: Any) -> Any:
        built.append(kwargs)
        return searcher

    monkeypatch.setattr(web_tool, "ExaWebEnricher", build)
    return built


async def test_web_search_defaults_to_ddgs_and_returns_provenance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    searcher = _FakeSearcher(
        [
            _result(
                "https://hudl.example/profile/1",
                title="Maren Quillfeather - Hudl",
                snippet="Class of 2026",
            )
        ]
    )
    captured: list[tuple[Any, bool]] = []
    monkeypatch.setattr(settings, "web_search_default_provider", "ddgs")
    _patch_free(monkeypatch, searcher, captured)

    result = await WebSearchTool().execute({"query": "Maren Quillfeather"})

    assert result["status"] == "ok"
    assert result["provider"] == "ddgs"
    assert result["mode"] == "web"
    assert result["retrieved_at"]
    assert result["results"][0] == {
        "rank": 1,
        "url": "https://hudl.example/profile/1",
        "title": "Maren Quillfeather - Hudl",
        "description": "Class of 2026",
        "source_engine": "ddgs",
    }
    assert captured == [(None, False)]
    assert searcher.calls == [("Maren Quillfeather", 10, None)]


async def test_web_search_accepts_explicit_searxng(monkeypatch: pytest.MonkeyPatch) -> None:
    searcher = _FakeSearcher()
    captured: list[tuple[Any, bool]] = []
    _patch_free(monkeypatch, searcher, captured)

    result = await WebSearchTool().execute(
        {"query": "Maren Quillfeather", "provider": "searxng", "limit": 3}
    )

    assert result["status"] == "ok"
    assert result["provider"] == "searxng"
    assert captured == [("searxng", False)]
    assert searcher.calls == [("Maren Quillfeather", 3, None)]


async def test_web_search_news_mode_passes_recency_and_dates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    searcher = _FakeSearcher(
        [
            _result(
                "https://news.example/award",
                title="Supplier wins award",
                source_engine="google_news",
                published_at="2026-11-02T10:00:00+00:00",
                publisher="Example News",
            )
        ]
    )
    captured: list[tuple[Any, bool]] = []
    monkeypatch.setattr(settings, "web_search_default_provider", "ddgs")
    _patch_free(monkeypatch, searcher, captured)

    result = await WebSearchTool().execute(
        {"query": "supplier award", "mode": "news", "recency": "week"}
    )

    assert result["status"] == "ok"
    assert result["provider"] == "news_feeds"
    assert result["mode"] == "news"
    assert result["results"][0]["published_at"] == "2026-11-02T10:00:00+00:00"
    assert result["results"][0]["publisher"] == "Example News"
    assert captured == [(None, True)]
    assert searcher.calls == [("supplier award", 10, "week")]


async def test_web_search_free_news_default_is_the_feed_searcher(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "web_search_default_provider", "ddgs")
    name, searcher = web_tool._free_searcher(None, news=True)
    assert name == "news_feeds"
    assert isinstance(searcher, NewsFeedSearcher)


async def test_web_search_rejects_bad_mode_and_recency() -> None:
    tool = WebSearchTool()
    assert (await tool.execute({"query": "x", "mode": "images"}))["status"] == "error"
    assert (await tool.execute({"query": "x", "recency": "decade"}))["status"] == "error"


async def test_web_search_rejects_removed_codex_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = await WebSearchTool().execute({"query": "company", "provider": "codex"})
    assert result["status"] == "not_configured"
    assert "unsupported web search provider" in result["error"]
    assert WebSearchTool().schema()["parameters"]["properties"]["provider"]["enum"] == [
        "ddgs",
        "searxng",
        "exa",
    ]


async def test_web_search_uses_the_organizations_exa_key_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    exa = _FakeSearcher([_result(source_engine="exa")])
    built = _patch_exa(monkeypatch, exa)
    _patch_free(monkeypatch, _FakeSearcher(error=AssertionError("free path must not run")))

    result = await WebSearchTool("org-key").execute(
        {"query": "supplier", "mode": "news", "recency": "month"}
    )

    assert result["status"] == "ok"
    assert result["provider"] == "exa"
    assert built[0]["api_key"] == "org-key"
    assert built[0]["news"] is True
    assert exa.calls == [("supplier", 10, "month")]


async def test_web_search_falls_back_to_free_default_when_exa_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_exa(monkeypatch, _FakeSearcher(error=EnrichmentProviderError("quota exhausted")))
    free = _FakeSearcher([_result()])
    monkeypatch.setattr(settings, "web_search_default_provider", "ddgs")
    _patch_free(monkeypatch, free)

    result = await WebSearchTool("org-key").execute({"query": "supplier"})

    assert result["status"] == "ok"
    assert result["provider"] == "ddgs"
    assert result["fallback_reason"] == "quota exhausted"
    assert free.calls == [("supplier", 10, None)]


async def test_web_search_falls_back_when_exa_refuses_the_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_exa(monkeypatch, _FakeSearcher(error=EnrichmentAuthError("HTTP 401")))
    monkeypatch.setattr(settings, "web_search_default_provider", "ddgs")
    _patch_free(monkeypatch, _FakeSearcher([_result()]))

    result = await WebSearchTool("bad-key").execute({"query": "supplier"})

    assert result["status"] == "ok"
    assert result["provider"] == "ddgs"
    assert "Exa API key was refused" in result["fallback_reason"]


async def test_web_search_explicit_exa_reports_its_own_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_exa(monkeypatch, _FakeSearcher(error=EnrichmentAuthError("HTTP 401")))
    _patch_free(monkeypatch, _FakeSearcher(error=AssertionError("no fallback when explicit")))

    result = await WebSearchTool("bad-key").execute({"query": "supplier", "provider": "exa"})

    assert result["status"] == "not_configured"
    assert web_tool.SECRET_EXA_API_KEY in result["error"]


async def test_web_search_explicit_exa_without_a_key_is_not_configured() -> None:
    result = await WebSearchTool().execute({"query": "supplier", "provider": "exa"})
    assert result["status"] == "not_configured"
    assert web_tool.SECRET_EXA_API_KEY in result["error"]


async def test_web_search_batches_queries_and_merges_duplicate_urls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class QueryAwareSearcher:
        def search(
            self, query: str, *, num_results: int, recency: str | None = None
        ) -> list[WebSearchResult]:
            assert num_results == 3
            common = _result(
                "https://EXAMPLE.com/profile/"
                if query == "identity 1"
                else "https://example.com/profile#about",
                title="Shared profile",
                snippet=f"Found by {query}",
            )
            unique = _result(f"https://example.com/{query[-1]}", title=f"Result for {query}")
            return [common, unique]

    _patch_free(monkeypatch, QueryAwareSearcher())

    result = await WebSearchTool().execute(
        {"queries": ["identity 1", "identity 2"], "provider": "ddgs", "limit": 3}
    )

    assert result["status"] == "ok"
    assert result["query_count"] == 2
    assert result["count"] == 3
    assert result["queries"] == [
        {"query": "identity 1", "status": "ok", "provider": "ddgs", "count": 2},
        {"query": "identity 2", "status": "ok", "provider": "ddgs", "count": 2},
    ]
    assert result["results"][0]["query_matches"] == [
        {"query": "identity 1", "rank": 1},
        {"query": "identity 2", "rank": 1},
    ]


async def test_web_search_batch_preserves_partial_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class PartialSearcher:
        def search(
            self, query: str, *, num_results: int, recency: str | None = None
        ) -> list[WebSearchResult]:
            if query == "throttled":
                raise WebSearchProviderError("upstream throttled")
            return [_result("https://example.com/working", title="Working result")]

    _patch_free(monkeypatch, PartialSearcher())

    result = await WebSearchTool().execute(
        {"queries": ["working", "throttled"], "provider": "ddgs"}
    )

    assert result["status"] == "partial"
    assert result["count"] == 1
    assert result["queries"] == [
        {"query": "working", "status": "ok", "provider": "ddgs", "count": 1},
        {"query": "throttled", "status": "unavailable", "error": "upstream throttled"},
    ]


async def test_web_search_surfaces_provider_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_free(monkeypatch, _FakeSearcher(error=WebSearchProviderError("upstream throttled")))

    result = await WebSearchTool().execute({"query": "Example Athlete"})

    assert result == {"status": "unavailable", "error": "upstream throttled"}


async def test_web_search_validates_input() -> None:
    tool = WebSearchTool()
    assert (await tool.execute({}))["status"] == "error"
    assert (await tool.execute({"query": "  "}))["status"] == "error"
    assert (await tool.execute({"query": "ok", "queries": ["also"]}))["status"] == "error"
    assert (await tool.execute({"queries": []}))["status"] == "error"
    assert (await tool.execute({"queries": ["ok"] * 9}))["status"] == "error"
    assert (await tool.execute({"queries": ["same", "same"]}))["status"] == "error"
    assert (await tool.execute({"query": "ok", "limit": "bad"}))["status"] == "error"
    assert (await tool.execute({"query": "x" * 1_001}))["status"] == "error"
