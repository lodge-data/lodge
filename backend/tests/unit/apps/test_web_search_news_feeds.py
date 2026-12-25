from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import pytest

import backend.core.web_search.news_feeds as news_feeds
from backend.core.web_search import NewsFeedSearcher, WebSearchProviderError


def _rss_date(days_ago: float) -> str:
    return format_datetime(datetime.now(timezone.utc) - timedelta(days=days_ago))


def _google_feed() -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Google News</title>
<item>
  <title>Supplier wins trailer contract - Defense Daily</title>
  <link>https://news.google.com/rss/articles/abc123</link>
  <pubDate>{_rss_date(2)}</pubDate>
  <source url="https://www.defensedaily.com">Defense Daily</source>
</item>
<item>
  <title>Old plant news - Local Paper</title>
  <link>https://news.google.com/rss/articles/old</link>
  <pubDate>{_rss_date(40)}</pubDate>
  <source url="https://local.example">Local Paper</source>
</item>
</channel></rss>"""


def _bing_feed() -> str:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>Bing News</title>
<item>
  <title>Fabricator expands Wisconsin plant</title>
  <link>http://www.bing.com/news/apiclick.aspx?ref=FexRss&amp;aid=&amp;tid=1&amp;url=https%3a%2f%2fbiz.example%2fexpansion&amp;c=1</link>
  <description>&lt;b&gt;Fabricator&lt;/b&gt; adds 200 jobs.</description>
  <pubDate>{_rss_date(1)}</pubDate>
</item>
<item>
  <title>Supplier wins trailer contract</title>
  <link>http://www.bing.com/news/apiclick.aspx?url=https%3a%2f%2fother.example%2fsame-story</link>
  <pubDate>{_rss_date(2.5)}</pubDate>
</item>
</channel></rss>"""


class _FakeClient:
    responses: dict[str, httpx.Response] = {}
    calls: list[tuple[str, dict]] = []

    def __init__(self, **kwargs) -> None:
        assert kwargs["follow_redirects"] is False

    def __enter__(self):
        return self

    def __exit__(self, *_args) -> None:
        return None

    def get(self, url: str, *, params: dict) -> httpx.Response:
        type(self).calls.append((url, params))
        response = type(self).responses[url]
        if isinstance(response, Exception):
            raise response
        return response


@pytest.fixture
def feeds(monkeypatch: pytest.MonkeyPatch) -> type[_FakeClient]:
    _FakeClient.calls = []
    _FakeClient.responses = {
        news_feeds._GOOGLE_NEWS_URL: httpx.Response(200, text=_google_feed()),
        news_feeds._BING_NEWS_URL: httpx.Response(200, text=_bing_feed()),
    }
    monkeypatch.setattr(news_feeds.httpx, "Client", _FakeClient)
    return _FakeClient


def test_news_merges_feeds_newest_first_with_dates_and_publishers(feeds) -> None:
    results = NewsFeedSearcher().search("trailer contract", num_results=10)

    assert [result.title for result in results] == [
        "Fabricator expands Wisconsin plant",
        "Supplier wins trailer contract",
        "Old plant news",
    ]
    bing, google, _ = results
    assert bing.url == "https://biz.example/expansion"
    assert bing.snippet == "Fabricator adds 200 jobs."
    assert bing.publisher == "biz.example"
    assert google.publisher == "Defense Daily"
    assert google.snippet == "Publisher site: https://www.defensedaily.com"
    assert all(result.published_at for result in results)


def test_news_recency_filters_old_items_and_scopes_google_query(feeds) -> None:
    results = NewsFeedSearcher().search("trailer contract", num_results=10, recency="month")

    assert "Old plant news" not in [result.title for result in results]
    google_params = dict(feeds.calls)[news_feeds._GOOGLE_NEWS_URL]
    assert google_params["q"] == "trailer contract when:30d"


def test_news_keeps_working_when_one_feed_fails(feeds) -> None:
    feeds.responses[news_feeds._BING_NEWS_URL] = httpx.Response(503)

    results = NewsFeedSearcher().search("trailer contract", num_results=10)

    assert {result.source_engine for result in results} == {"google_news"}


def test_news_raises_when_every_feed_fails(feeds) -> None:
    feeds.responses[news_feeds._GOOGLE_NEWS_URL] = httpx.ConnectTimeout("slow")
    feeds.responses[news_feeds._BING_NEWS_URL] = httpx.Response(200, text="not xml <")

    with pytest.raises(WebSearchProviderError, match="google_news timed out"):
        NewsFeedSearcher().search("anything", num_results=5)
