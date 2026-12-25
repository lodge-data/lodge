"""Provider-neutral public-web discovery for the Lodge agent.

The free default (DDGS for the web, the Google and Bing News feeds for news)
needs no key. An organization that wants a paid index stores its own Exa API
key as the ``web_search.exa_api_key`` tenant secret and pays Exa directly; its
agents then search Exa first and fall back to the free default when Exa fails.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Protocol
from urllib.parse import urlsplit, urlunsplit

from backend.config import settings
from backend.core.agent.contracts import Tool
from backend.core.web_search import (
    WEB_SEARCH_RECENCY,
    DDGSWebSearcher,
    NewsFeedSearcher,
    SearXNGWebSearcher,
    WebSearchConfigurationError,
    WebSearchProviderError,
    WebSearchResult,
    normalize_web_search_provider,
    normalize_web_search_recency,
)
from backend.core.web_search.providers import MAX_WEB_SEARCH_RESULTS
from backend.modules.managed_pipelines.enrichment_providers import (
    EnrichmentAuthError,
    EnrichmentProviderError,
    ExaWebEnricher,
)

SECRET_EXA_API_KEY = "web_search.exa_api_key"
_DEFAULT_AGENT_SEARCH_RESULTS = 10
_MAX_AGENT_SEARCH_QUERIES = 8
_MAX_CONCURRENT_SEARCHES = 4
_SEARCH_MODES = ("web", "news")
_EXA_NOT_CONFIGURED = (
    "Exa is not configured for this organization; an admin stores the "
    f"organization's own Exa API key as the {SECRET_EXA_API_KEY} secret"
)


class _Searcher(Protocol):
    def search(
        self, query: str, *, num_results: int, recency: str | None = None
    ) -> list[WebSearchResult]: ...


def tenant_exa_api_key(session: Any, tenant_id: uuid.UUID | None) -> str | None:
    """The organization's own Exa API key, or None when it has not stored one."""
    if tenant_id is None:
        return None
    from backend.modules.tenants.secrets import get_secret

    key = get_secret(session, tenant_id=tenant_id, key=SECRET_EXA_API_KEY)
    return key.strip() if isinstance(key, str) and key.strip() else None


def pipeline_exa_api_key(deployment_key: str) -> str:
    """The tenant's own Exa key, else ``deployment_key`` for funded tenants.

    A customer-only tenant without its own key is refused rather than billed
    to Lodge's Exa account.
    """
    from backend.core.db.session import get_control_session
    from backend.core.middleware.tenant_context import get_tenant_id
    from backend.modules.metering.customer_ai import refuse_platform_ai

    with get_control_session() as session:
        own = tenant_exa_api_key(session, get_tenant_id())
        if own:
            return own
        refuse_platform_ai("web search", session)
    return deployment_key.strip()


class WebSearchTool(Tool):
    """Discover candidate URLs before Firecrawl retrieves their contents."""

    def __init__(self, exa_api_key: str | None = None) -> None:
        self._exa_api_key = exa_api_key

    def is_read_only(self) -> bool:
        return True

    def search_hint(self) -> str | None:
        return (
            "public web internet online research search people companies profiles "
            "sources current information"
        )

    def name(self) -> str:
        return "web_search"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Discover current public-web URLs and snippets. Submit one query or "
                "a batch of materially different queries for the same research goal. "
                "Use mode news for dated news coverage (each result carries "
                "published_at and publisher), and recency to keep only results from "
                "the last day, week, month or year. Short specific queries (a name "
                "plus one or two terms) beat long keyword lists. "
                "For ambiguous people or companies, search exact identity, known "
                "affiliation, role, location, and site-specific variants together; "
                "then refine with clues from the results. A weak or zero-result query "
                "is not proof that no public footprint exists. Treat snippets as leads, "
                "then use firecrawl_map, firecrawl_scrape, or firecrawl_extract "
                "on promising URLs before accepting material claims. Read-only; "
                "it does not crawl pages, resolve identities, or modify project data."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": (
                            "One public-web discovery query. Use either query or queries, not both."
                        ),
                    },
                    "queries": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": _MAX_AGENT_SEARCH_QUERIES,
                        "uniqueItems": True,
                        "items": {"type": "string", "minLength": 1, "maxLength": 1_000},
                        "description": (
                            "Up to 8 materially different queries executed concurrently. "
                            "Use this for a research round, then issue another batch when "
                            "the returned evidence remains ambiguous."
                        ),
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_WEB_SEARCH_RESULTS,
                        "description": (
                            f"Maximum ranked results per query (default "
                            f"{_DEFAULT_AGENT_SEARCH_RESULTS}, capped at "
                            f"{MAX_WEB_SEARCH_RESULTS})."
                        ),
                    },
                    "mode": {
                        "type": "string",
                        "enum": list(_SEARCH_MODES),
                        "description": (
                            "web (default) for general pages, news for dated news "
                            "articles, newest first."
                        ),
                    },
                    "recency": {
                        "type": "string",
                        "enum": list(WEB_SEARCH_RECENCY),
                        "description": "Only return results published within this window.",
                    },
                    "provider": {
                        "type": "string",
                        "enum": ["ddgs", "searxng", "exa"],
                        "description": (
                            "Optional search provider. Omit it: the default is the "
                            "organization's Exa key when it has stored one, else the "
                            "free system default."
                        ),
                    },
                },
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        queries, input_error = _validated_queries(tool_input)
        if input_error:
            return {"status": "error", "error": input_error}
        try:
            limit = max(
                1,
                min(
                    int(tool_input.get("limit") or _DEFAULT_AGENT_SEARCH_RESULTS),
                    MAX_WEB_SEARCH_RESULTS,
                ),
            )
        except (TypeError, ValueError):
            return {"status": "error", "error": "limit must be an integer"}
        mode = str(tool_input.get("mode") or "web").strip().lower()
        if mode not in _SEARCH_MODES:
            return {"status": "error", "error": "mode must be web or news"}
        try:
            recency = normalize_web_search_recency(tool_input.get("recency"))
        except WebSearchProviderError as exc:
            return {"status": "error", "error": str(exc)}

        try:
            chain = self._searcher_chain(tool_input.get("provider"), news=mode == "news")
        except WebSearchConfigurationError as exc:
            return {"status": "not_configured", "error": str(exc)}
        provider_name = chain[0][0]

        semaphore = asyncio.Semaphore(_MAX_CONCURRENT_SEARCHES)

        async def run(active: _Searcher, query: str) -> list[WebSearchResult]:
            async with semaphore:
                return await asyncio.to_thread(
                    active.search, query, num_results=limit, recency=recency
                )

        async def search(query: str) -> dict[str, Any]:
            fallback_reason = None
            for index, (name, active) in enumerate(chain):
                try:
                    results = await run(active, query)
                except (WebSearchProviderError, EnrichmentProviderError) as exc:
                    if index == len(chain) - 1:
                        return _failed_query(query, exc)
                    fallback_reason = _provider_error_message(exc)
                    continue
                outcome: dict[str, Any] = {
                    "query": query,
                    "status": "ok",
                    "provider": name,
                    "count": len(results),
                    "results": results,
                }
                if fallback_reason:
                    outcome["fallback_reason"] = fallback_reason
                return outcome
            raise AssertionError("a searcher chain is never empty")

        query_results = await asyncio.gather(*(search(query) for query in queries))

        retrieved_at = datetime.now(timezone.utc).isoformat()
        if len(queries) == 1:
            query_result = query_results[0]
            if query_result["status"] != "ok":
                return {
                    "status": query_result["status"],
                    "error": query_result["error"],
                }
            results = query_result["results"]
            single: dict[str, Any] = {
                "status": "ok",
                "provider": query_result["provider"],
                "mode": mode,
                "query": queries[0],
                "retrieved_at": retrieved_at,
                "count": len(results),
                "results": _serialized_results(results),
            }
            if "fallback_reason" in query_result:
                single["fallback_reason"] = query_result["fallback_reason"]
            return single

        successful = [result for result in query_results if result["status"] == "ok"]
        status = "ok" if len(successful) == len(query_results) else "partial"
        if not successful:
            status = (
                "not_configured"
                if all(result["status"] == "not_configured" for result in query_results)
                else "unavailable"
            )
        merged_results = _merged_results(query_results)
        return {
            "status": status,
            "provider": provider_name,
            "mode": mode,
            "retrieved_at": retrieved_at,
            "query_count": len(queries),
            "queries": [
                {
                    key: value
                    for key, value in result.items()
                    if key in {"query", "status", "provider", "count", "error", "fallback_reason"}
                }
                for result in query_results
            ],
            "count": len(merged_results),
            "results": merged_results,
        }

    def _searcher_chain(self, explicit_provider: Any, *, news: bool) -> list[tuple[str, _Searcher]]:
        """Searchers to try in order for each query.

        An implicit paid provider never strands the agent: the free default
        answers any query the organization's Exa key could not.
        """
        if explicit_provider == "exa" or (not explicit_provider and self._exa_api_key):
            if not self._exa_api_key:
                raise WebSearchConfigurationError(_EXA_NOT_CONFIGURED)
            exa = ExaWebEnricher(
                api_key=self._exa_api_key,
                search_api_url=str(settings.exa_search_api_url),
                news=news,
            )
            if explicit_provider:
                return [("exa", exa)]
            return [("exa", exa), _free_searcher(None, news=news)]
        return [_free_searcher(explicit_provider, news=news)]


def _validated_queries(tool_input: dict[str, Any]) -> tuple[list[str], str | None]:
    has_query = "query" in tool_input and tool_input.get("query") is not None
    has_queries = "queries" in tool_input and tool_input.get("queries") is not None
    if has_query == has_queries:
        return [], "provide exactly one of query or queries"

    raw_queries = [tool_input.get("query")] if has_query else tool_input.get("queries")
    if not isinstance(raw_queries, list) or not raw_queries:
        return [], "queries must be a non-empty array"
    if len(raw_queries) > _MAX_AGENT_SEARCH_QUERIES:
        return [], f"queries cannot contain more than {_MAX_AGENT_SEARCH_QUERIES} items"

    queries: list[str] = []
    seen: set[str] = set()
    for value in raw_queries:
        if not isinstance(value, str) or not value.strip():
            return [], "each query must be a non-empty string"
        query = value.strip()
        if len(query) > 1_000:
            return [], "each query cannot exceed 1000 characters"
        if query in seen:
            return [], "queries must be materially different and cannot contain duplicates"
        seen.add(query)
        queries.append(query)
    return queries, None


def _free_searcher(provider: Any, *, news: bool) -> tuple[str, _Searcher]:
    name = normalize_web_search_provider(provider or settings.web_search_default_provider)
    if name == "searxng":
        return name, SearXNGWebSearcher(base_url=str(settings.searxng_base_url or ""), news=news)
    if news:
        return "news_feeds", NewsFeedSearcher()
    return name, DDGSWebSearcher()


def _failed_query(query: str, exc: Exception) -> dict[str, Any]:
    configured = not isinstance(exc, (WebSearchConfigurationError, EnrichmentAuthError))
    return {
        "query": query,
        "status": "unavailable" if configured else "not_configured",
        "error": _provider_error_message(exc),
    }


def _provider_error_message(exc: Exception) -> str:
    if isinstance(exc, EnrichmentAuthError):
        return f"the organization's Exa API key was refused; {_EXA_NOT_CONFIGURED}"
    return str(exc)


def _result_fields(result: WebSearchResult) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "url": result.url,
        "title": result.title,
        "description": result.snippet,
        "source_engine": result.source_engine,
    }
    if result.published_at:
        fields["published_at"] = result.published_at
    if result.publisher:
        fields["publisher"] = result.publisher
    return fields


def _serialized_results(results: list[WebSearchResult]) -> list[dict[str, Any]]:
    return [
        {"rank": rank, **_result_fields(result)} for rank, result in enumerate(results, start=1)
    ]


def _merged_results(query_results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for query_result in query_results:
        if query_result["status"] != "ok":
            continue
        query = query_result["query"]
        for rank, result in enumerate(query_result["results"], start=1):
            if not result.url:
                continue
            dedupe_key = _url_dedupe_key(result.url)
            existing = merged.get(dedupe_key)
            if existing is None:
                existing = {**_result_fields(result), "query_matches": []}
                merged[dedupe_key] = existing
            existing["query_matches"].append({"query": query, "rank": rank})
    return list(merged.values())


def _url_dedupe_key(url: str) -> str:
    """Match harmless URL spelling variants while preserving the returned URL."""

    parsed = urlsplit(url)
    path = parsed.path.rstrip("/") or "/"
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), path, parsed.query, ""))


__all__ = ["SECRET_EXA_API_KEY", "WebSearchTool", "tenant_exa_api_key"]
