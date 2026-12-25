"""The Reddit thread reader: only Reddit links, authenticated, summarized."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from backend.core.agent import reddit_thread_tool as reddit
from backend.core.agent.reddit_thread_tool import (
    RedditThreadTool,
    reddit_api_path,
    summarize_thread,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "url, expected",
    [
        (
            "https://www.reddit.com/r/LocalLLaMA/comments/1wn4v0b/how_would_you/",
            ("/r/LocalLLaMA/comments/1wn4v0b", None),
        ),
        (
            "https://old.reddit.com/r/aislop/comments/1wjlnn3/c/pakbnue?context=3",
            ("/r/aislop/comments/1wjlnn3/_/pakbnue", "pakbnue"),
        ),
        ("https://reddit.com/r/foo/comments/abc12", ("/r/foo/comments/abc12", None)),
    ],
)
def test_reddit_links_map_to_the_api_path(url, expected) -> None:
    assert reddit_api_path(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.com/r/foo/comments/abc12/",
        "https://www.reddit.com.evil.example/r/foo/comments/abc12/",
        "https://www.reddit.com/user/someone",
        "https://www.reddit.com/r/foo/",
        "file:///etc/passwd",
        "",
    ],
)
def test_anything_but_a_reddit_thread_is_refused(url) -> None:
    assert reddit_api_path(url) is None


def _listing(focused: str | None = None) -> list:
    comments = [
        {"kind": "t1", "data": {"id": "c1", "author": "a", "score": 5, "body": "first"}},
        {"kind": "t1", "data": {"id": "c2", "author": "b", "score": 2, "body": "second"}},
        {"kind": "more", "data": {}},
    ]
    return [
        {
            "data": {
                "children": [
                    {
                        "data": {
                            "subreddit_name_prefixed": "r/LocalLLaMA",
                            "title": "Extracting entities from 5M court decisions",
                            "author": "khiladi1729",
                            "selftext": "We run a legal-tech startup and our pipeline is a mess.",
                            "is_self": True,
                            "permalink": "/r/LocalLLaMA/comments/1wn4v0b/x/",
                            "score": 40,
                            "num_comments": 12,
                        }
                    }
                ]
            }
        },
        {"data": {"children": comments}},
    ]


def test_the_thread_is_summarized_with_the_focused_comment() -> None:
    summary = summarize_thread(_listing(), "c2")
    assert summary["post_text"].startswith("We run a legal-tech startup")
    assert summary["focused_comment"]["body"] == "second"
    assert [c["id"] for c in summary["top_comments"]] == ["c1"]
    assert summary["permalink"] == "https://www.reddit.com/r/LocalLLaMA/comments/1wn4v0b/x/"


def test_the_tool_authenticates_then_reads_from_the_api_host(monkeypatch) -> None:
    reddit._TOKENS.clear()
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url)))
        if request.url.host == "www.reddit.com":
            assert request.headers["authorization"].startswith("Basic ")
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        assert request.url.host == "oauth.reddit.com"
        assert request.headers["authorization"] == "Bearer tok"
        return httpx.Response(200, json=_listing())

    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        reddit.httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=transport, **kwargs),
    )
    tool = RedditThreadTool(("id", "secret"))
    result = asyncio.run(
        tool.execute({"url": "https://www.reddit.com/r/LocalLLaMA/comments/1wn4v0b/x/"})
    )

    assert result["author"] == "khiladi1729"
    assert [host for _, host in seen] == [
        "https://www.reddit.com/api/v1/access_token",
        "https://oauth.reddit.com/r/LocalLLaMA/comments/1wn4v0b?limit=50&depth=2&raw_json=1",
    ]
    assert tool.schema()["parameters"]["required"] == ["url"]


def test_a_non_reddit_url_is_refused_without_a_request() -> None:
    result = asyncio.run(RedditThreadTool(("id", "s")).execute({"url": "https://example.com/"}))
    assert "error" in result


_FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <category term="LegalNews" label="r/LegalNews"/>
  <entry>
    <author><name>/u/Thin_Trick_5507</name></author>
    <content type="html">&lt;p&gt;Our records are a mess.&lt;/p&gt;</content>
    <id>t3_1wn6y83</id>
    <link href="https://www.reddit.com/r/LegalNews/comments/1wn6y83/big_balls/" />
    <published>2026-09-22T20:00:00+00:00</published>
    <title>Big Balls Now Exposed</title>
  </entry>
  <entry>
    <author><name>/u/No_Ad_1501</name></author>
    <content type="html">&lt;p&gt;Any chance these dudes get pinched?&lt;/p&gt;</content>
    <id>t1_pbg3dos</id>
    <title>/u/No_Ad_1501 on Big Balls Now Exposed</title>
  </entry>
</feed>"""


def test_a_link_maps_to_its_thread_feed() -> None:
    from backend.core.agent.reddit_thread_tool import reddit_feed_path

    comment_link = "https://www.reddit.com/r/LegalNews/comments/1wn6y83/c/pbg3dos?context=3"
    assert reddit_feed_path(comment_link) == "/r/LegalNews/comments/1wn6y83/c/pbg3dos/.rss"
    assert reddit_feed_path("https://old.reddit.com/r/xy/comments/abc12/slug/") == (
        "/r/xy/comments/abc12/.rss"
    )
    assert reddit_feed_path("https://example.com/r/x/comments/abc12/") is None


def test_the_feed_is_summarized_with_the_focused_comment() -> None:
    from backend.core.agent.reddit_thread_tool import summarize_feed

    summary = summarize_feed(_FEED, "pbg3dos")
    assert summary["subreddit"] == "r/LegalNews"
    assert summary["author"] == "Thin_Trick_5507"
    assert summary["post_text"] == "Our records are a mess."
    assert summary["focused_comment"]["body"] == "Any chance these dudes get pinched?"
    assert summary["top_comments"] == []


def test_without_an_app_the_tool_reads_the_public_feed(monkeypatch) -> None:
    reddit._feed_next_allowed = 0.0
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(200, text=_FEED, headers={"x-ratelimit-remaining": "5"})

    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        reddit.httpx, "AsyncClient", lambda **kwargs: real_client(transport=transport, **kwargs)
    )
    result = asyncio.run(
        RedditThreadTool().execute(
            {"url": "https://www.reddit.com/r/LegalNews/comments/1wn6y83/c/pbg3dos?context=3"}
        )
    )

    assert requested == ["https://www.reddit.com/r/LegalNews/comments/1wn6y83/c/pbg3dos/.rss"]
    assert result["focused_comment"]["author"] == "No_Ad_1501"


def test_a_rate_limited_feed_waits_once_then_reports(monkeypatch) -> None:
    reddit._feed_next_allowed = 0.0
    slept: list[float] = []

    async def _sleep(seconds: float) -> None:
        slept.append(seconds)

    def handler(request: httpx.Request) -> httpx.Response:
        limited = {"x-ratelimit-reset": "3", "x-ratelimit-remaining": "0"}
        return httpx.Response(429, headers=limited)

    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        reddit.httpx, "AsyncClient", lambda **kwargs: real_client(transport=transport, **kwargs)
    )
    monkeypatch.setattr(reddit.asyncio, "sleep", _sleep)
    result = asyncio.run(
        RedditThreadTool().execute({"url": "https://www.reddit.com/r/xy/comments/abc12/"})
    )

    assert "rate limiting" in result["error"]
    assert len(slept) == 2 and slept[1] >= 2.5
    reddit._feed_next_allowed = 0.0


def test_feed_rejects_xml_entity_expansion():
    payload = '<!DOCTYPE feed [<!ENTITY secret "private">]><feed>&secret;</feed>'
    result = reddit.summarize_feed(payload, None)
    assert "error" in result
    assert "private" not in str(result)
