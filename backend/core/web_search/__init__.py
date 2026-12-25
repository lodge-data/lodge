"""Provider-neutral live web search."""

from backend.core.web_search.news_feeds import NewsFeedSearcher
from backend.core.web_search.providers import (
    RESEARCH_USER_AGENT,
    WEB_SEARCH_RECENCY,
    WEB_SEARCH_RECENCY_WINDOW,
    DDGSWebSearcher,
    SearXNGWebSearcher,
    WebSearchConfigurationError,
    WebSearchProviderError,
    WebSearchResult,
    normalize_web_search_provider,
    normalize_web_search_recency,
)

__all__ = [
    "RESEARCH_USER_AGENT",
    "WEB_SEARCH_RECENCY",
    "WEB_SEARCH_RECENCY_WINDOW",
    "DDGSWebSearcher",
    "NewsFeedSearcher",
    "SearXNGWebSearcher",
    "WebSearchConfigurationError",
    "WebSearchProviderError",
    "WebSearchResult",
    "normalize_web_search_provider",
    "normalize_web_search_recency",
]
