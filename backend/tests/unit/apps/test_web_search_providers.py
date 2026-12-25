from __future__ import annotations

import httpx
import pytest

import backend.core.web_search.providers as providers
from backend.core.web_search import (
    DDGSWebSearcher,
    SearXNGWebSearcher,
    WebSearchConfigurationError,
    WebSearchProviderError,
)


class _FakeDDGS:
    calls: list[dict] = []
    rows: list[dict] = []

    def __init__(self, *, timeout: float) -> None:
        type(self).calls.append({"timeout": timeout})

    def text(self, query: str, **kwargs):
        type(self).calls[-1].update({"query": query, **kwargs})
        return list(type(self).rows)


def test_ddgs_search_shapes_deduplicates_and_caps(monkeypatch: pytest.MonkeyPatch) -> None:
    _FakeDDGS.calls = []
    _FakeDDGS.rows = [
        {
            "title": "Athlete profile",
            "href": "https://example.com/athlete",
            "body": "Class of 2026",
        },
        {
            "title": "Duplicate",
            "href": "https://example.com/athlete",
            "body": "Same URL",
        },
        {"title": "Unsafe", "href": "javascript:alert(1)", "body": "drop"},
        {"title": "Roster", "href": "https://school.example/roster", "body": "Roster"},
    ]
    monkeypatch.setattr(providers, "DDGS", _FakeDDGS)

    results = DDGSWebSearcher(timeout_seconds=7).search("Example Athlete", num_results=99)

    assert [result.url for result in results] == [
        "https://example.com/athlete",
        "https://school.example/roster",
    ]
    assert results[0].source_engine == "ddgs"
    assert _FakeDDGS.calls == [
        {
            "timeout": 7,
            "query": "Example Athlete",
            "region": "us-en",
            "safesearch": "moderate",
            "timelimit": None,
            "max_results": providers.MAX_WEB_SEARCH_RESULTS,
            "backend": providers._DDGS_WEB_BACKENDS,
        }
    ]


def test_ddgs_search_names_web_engines_and_maps_recency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _FakeDDGS.calls = []
    _FakeDDGS.rows = []
    monkeypatch.setattr(providers, "DDGS", _FakeDDGS)

    DDGSWebSearcher().search("supplier award", num_results=5, recency="week")

    call = _FakeDDGS.calls[0]
    assert call["timelimit"] == "w"
    engines = call["backend"].split(",")
    # Encyclopedia engines outrank every web engine under "auto" and crowd out
    # real results, so they are never requested.
    assert "auto" not in engines
    assert "wikipedia" not in engines and "grokipedia" not in engines
    assert {"yahoo", "bing"} <= set(engines)


def test_recency_is_validated() -> None:
    assert providers.normalize_web_search_recency(None) is None
    assert providers.normalize_web_search_recency(" Month ") == "month"
    with pytest.raises(WebSearchProviderError):
        providers.normalize_web_search_recency("decade")


class _FakeHttpClient:
    response: httpx.Response
    calls: list[tuple[str, dict]] = []

    def __init__(self, **_kwargs) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_args) -> None:
        return None

    def get(self, url: str, *, params: dict) -> httpx.Response:
        type(self).calls.append((url, params))
        return type(self).response


def test_searxng_search_accepts_json_and_retains_engines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _FakeHttpClient.calls = []
    _FakeHttpClient.response = httpx.Response(
        200,
        json={
            "results": [
                {
                    "title": "Hudl",
                    "url": "https://hudl.example/profile",
                    "content": "Class of 2026",
                    "engines": ["google cse", "duckduckgo"],
                }
            ]
        },
    )
    monkeypatch.setattr(providers.httpx, "Client", _FakeHttpClient)

    results = SearXNGWebSearcher(base_url="http://searxng:8080/").search(
        "Example Athlete",
        num_results=5,
    )

    assert results[0].url == "https://hudl.example/profile"
    assert results[0].source_engine == "google cse,duckduckgo"
    assert _FakeHttpClient.calls[0][0] == "http://searxng:8080/search"
    assert _FakeHttpClient.calls[0][1] == {
        "q": "Example Athlete",
        "categories": "general",
        "language": "en-US",
    }


def test_searxng_search_falls_back_to_stock_html(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _FakeHttpClient.calls = []
    _FakeHttpClient.response = httpx.Response(
        200,
        text="""
        <article class="result">
          <h3><a href="https://school.example/roster">School roster</a></h3>
          <p class="content">Maren Quillfeather, Lakemont</p>
          <div class="engines"><span>google cse</span></div>
        </article>
        """,
        headers={"content-type": "text/html"},
    )
    monkeypatch.setattr(providers.httpx, "Client", _FakeHttpClient)

    results = SearXNGWebSearcher(base_url="https://search.example").search(
        "Example Athlete",
        num_results=5,
    )

    assert results[0].title == "School roster"
    assert results[0].snippet == "Maren Quillfeather, Lakemont"
    assert results[0].source_engine == "google cse"


@pytest.mark.parametrize(
    "url",
    [
        "",
        "file:///etc/passwd",
        "http://metadata.google.internal",
        "http://169.254.169.254",
        "http://[fd00:ec2::254]",
        "https://user:secret@search.example",
        "https://search.example?token=secret",
    ],
)
def test_searxng_rejects_unsafe_or_invalid_base_urls(url: str) -> None:
    with pytest.raises(WebSearchConfigurationError):
        SearXNGWebSearcher(base_url=url)


def test_searxng_surfaces_bot_challenge(monkeypatch: pytest.MonkeyPatch) -> None:
    _FakeHttpClient.response = httpx.Response(
        200,
        text="<html><h1>Making sure you're not a bot!</h1></html>",
        headers={"content-type": "text/html"},
    )
    monkeypatch.setattr(providers.httpx, "Client", _FakeHttpClient)

    with pytest.raises(WebSearchProviderError, match="bot challenge"):
        SearXNGWebSearcher(base_url="https://search.example").search(
            "Example Athlete",
            num_results=5,
        )


def test_searxng_news_mode_requests_news_category_and_time_range(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _FakeHttpClient.calls = []
    _FakeHttpClient.response = httpx.Response(
        200,
        json={
            "results": [
                {
                    "title": "Award",
                    "url": "https://news.example/award",
                    "publishedDate": "2026-11-02T10:00:00",
                }
            ]
        },
    )
    monkeypatch.setattr(providers.httpx, "Client", _FakeHttpClient)

    results = SearXNGWebSearcher(base_url="https://search.example", news=True).search(
        "award", num_results=5, recency="month"
    )

    assert results[0].published_at == "2026-11-02T10:00:00"
    assert _FakeHttpClient.calls[0][1] == {
        "q": "award",
        "categories": "news",
        "language": "en-US",
        "time_range": "month",
    }


def test_ddgs_retries_one_failed_engine_round(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts: list[str] = []

    class FlakyDDGS:
        def __init__(self, *, timeout: float) -> None:
            pass

        def text(self, query: str, **_kwargs):
            attempts.append(query)
            if len(attempts) == 1:
                raise RuntimeError("engine round failed")
            return [{"title": "Found", "href": "https://example.com/found", "body": ""}]

    monkeypatch.setattr(providers, "DDGS", FlakyDDGS)

    results = DDGSWebSearcher().search("supplier", num_results=5)

    assert [result.url for result in results] == ["https://example.com/found"]
    assert len(attempts) == 2


def test_ddgs_reports_failure_after_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    class DownDDGS:
        def __init__(self, *, timeout: float) -> None:
            pass

        def text(self, query: str, **_kwargs):
            raise RuntimeError("blocked")

    monkeypatch.setattr(providers, "DDGS", DownDDGS)

    with pytest.raises(WebSearchProviderError, match="DDGS web search failed"):
        DDGSWebSearcher().search("supplier", num_results=5)
