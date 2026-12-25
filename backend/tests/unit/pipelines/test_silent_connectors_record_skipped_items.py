"""Connectors that already skipped a missing item now record it, and stop hiding outages."""

from __future__ import annotations

import json
import socket
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources.bluesky import BlueskyConfigError, BlueskySource
from backend.core.connectors.sources.coingecko import CoinGeckoConfigError, CoinGeckoSource
from backend.core.connectors.sources.fred import FREDConfigError, FREDSource
from backend.core.connectors.sources.openfda import OpenFDAConfigError, OpenFDASource
from backend.core.connectors.sources.reddit import RedditSource
from backend.core.connectors.sources.reddit.config import RedditConfigError
from backend.core.connectors.sources.rss_atom import RSSAtomConfigError, RSSAtomSource
from backend.core.connectors.sources.sec_edgar import SECEDGARConfigError, SECEDGARSource
from backend.tests.unit.misc.skip_missing_items_helpers import (
    NO_RETRY_429_HEADERS,
    patch_httpx,
    read_all_streams,
)

pytestmark = pytest.mark.unit


def _json(payload: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=json.dumps(payload).encode())


def _recorded(source: Any) -> list[tuple[str, str]]:
    return [(item.kind, item.item) for item in source.skipped_items]


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a, **k: [(socket.AF_INET, 0, 0, "", ("93.184.216.34", 0))]
    )


# CoinGecko


def _coingecko_handler(request: httpx.Request) -> httpx.Response:
    if "/coins/gone/" in request.url.path:
        return httpx.Response(404, content=b"{}")
    if "/coins/limited/" in request.url.path:
        return httpx.Response(429, content=b"{}", headers=NO_RETRY_429_HEADERS)
    return _json({"prices": [[1_777_800_000_000, 1.0]], "market_caps": [], "total_volumes": []})


def test_coingecko_records_a_missing_coin_and_syncs_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_httpx(monkeypatch, _coingecko_handler)
    source = CoinGeckoSource(credentials={}, config={"coin_ids": ["bitcoin", "gone"]})

    records = read_all_streams(source)

    assert {r.data["coin_id"] for r in records} == {"bitcoin"}
    assert _recorded(source) == [("CoinGecko coin", "gone")]


def test_coingecko_fails_when_every_coin_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_httpx(monkeypatch, _coingecko_handler)
    source = CoinGeckoSource(credentials={}, config={"coin_ids": ["gone"]})

    with pytest.raises(CoinGeckoConfigError, match="gone"):
        read_all_streams(source)


def test_coingecko_still_raises_on_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_httpx(monkeypatch, _coingecko_handler)
    source = CoinGeckoSource(credentials={}, config={"coin_ids": ["bitcoin", "limited"]})

    with pytest.raises(httpx.HTTPStatusError):
        read_all_streams(source)
    assert not source.skipped_items


# Reddit


def _reddit_handler(missing_status: int):
    def handler(request: httpx.Request) -> httpx.Response:
        if "/r/gone/" in request.url.path:
            return httpx.Response(missing_status, content=b"")
        return _json({"kind": "Listing", "data": {"children": [], "after": None}})

    return handler


@pytest.mark.parametrize("status", [403, 404])
def test_reddit_records_a_missing_subreddit_and_syncs_the_rest(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    patch_httpx(monkeypatch, _reddit_handler(status))
    source = RedditSource(credentials={}, config={"subreddits": ["python", "gone"]})

    rows = read_all_streams(source)

    assert [(row.data["subreddit"], row.data["status"]) for row in rows] == [("gone", "skipped")]
    assert _recorded(source) == [("subreddit", "gone")]


def test_reddit_fails_when_no_subreddit_can_be_read(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_httpx(monkeypatch, lambda request: httpx.Response(404, content=b""))
    source = RedditSource(credentials={}, config={"subreddits": ["gone", "private"]})

    with pytest.raises(RedditConfigError, match=r"subreddits \(gone, private\)"):
        read_all_streams(source)


@pytest.mark.parametrize("answer", [httpx.Response(500, content=b""), _json({"kind": "Listing"})])
def test_reddit_outage_on_one_subreddit_is_a_failed_item_not_a_skip(
    monkeypatch: pytest.MonkeyPatch, answer: httpx.Response
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "/r/flaky/" in request.url.path:
            return answer
        return _json({"kind": "Listing", "data": {"children": [], "after": None}})

    patch_httpx(monkeypatch, handler)
    source = RedditSource(credentials={}, config={"subreddits": ["python", "flaky"]})

    rows = read_all_streams(source)

    assert [(row.data["subreddit"], row.data["status"]) for row in rows] == [("flaky", "error")]
    assert not source.skipped_items


# SEC EDGAR


def _edgar_handler(request: httpx.Request) -> httpx.Response:
    if "CIK0000000001" in request.url.path:
        return httpx.Response(404, content=b"")
    return _json({"name": "Apple Inc.", "tickers": ["AAPL"], "filings": {"recent": {}}})


def test_edgar_records_an_unknown_cik_and_syncs_the_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_httpx(monkeypatch, _edgar_handler)
    source = SECEDGARSource(credentials={}, config={"ciks": ["320193", "1"]})

    read_all_streams(source)

    assert _recorded(source) == [("SEC EDGAR CIK", "0000000001")]


def test_edgar_fails_when_every_cik_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_httpx(monkeypatch, _edgar_handler)
    source = SECEDGARSource(credentials={}, config={"ciks": ["1"]})

    with pytest.raises(SECEDGARConfigError, match="0000000001"):
        read_all_streams(source)


@pytest.mark.parametrize("status", [403, 500])
def test_edgar_still_raises_on_other_http_errors(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    patch_httpx(monkeypatch, lambda request: httpx.Response(status, content=b""))
    source = SECEDGARSource(credentials={}, config={"ciks": ["320193"]})

    with pytest.raises(httpx.HTTPStatusError):
        read_all_streams(source)
    assert not source.skipped_items


# FRED


def _fred_handler(request: httpx.Request) -> httpx.Response:
    if request.url.params.get("series_id") == "GONE":
        return _json(
            {"error_code": 400, "error_message": "Bad Request.  The series does not exist."}, 400
        )
    if request.url.path.endswith("/observations"):
        return _json({"observations": []})
    return _json({"seriess": [{"id": "GDP", "title": "GDP"}]})


def test_fred_records_a_missing_series_and_syncs_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_httpx(monkeypatch, _fred_handler)
    source = FREDSource(credentials={"api_key": "demo"}, config={"series_ids": ["GDP", "GONE"]})

    read_all_streams(source)

    assert _recorded(source) == [("FRED series", "GONE")]


def test_fred_fails_when_every_series_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_httpx(monkeypatch, _fred_handler)
    source = FREDSource(credentials={"api_key": "demo"}, config={"series_ids": ["GONE"]})

    with pytest.raises(FREDConfigError, match="GONE"):
        read_all_streams(source)


def test_fred_a_bad_api_key_400_is_not_a_missing_series(monkeypatch: pytest.MonkeyPatch) -> None:
    body = {"error_code": 400, "error_message": "Bad Request.  The api_key is not registered."}
    patch_httpx(monkeypatch, lambda request: _json(body, 400))
    source = FREDSource(credentials={"api_key": "bad"}, config={"series_ids": ["GDP"]})

    with pytest.raises(httpx.HTTPStatusError):
        read_all_streams(source)
    assert not source.skipped_items


def test_fred_raises_when_observations_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/observations"):
            return httpx.Response(503, content=b"")
        return _json({"seriess": [{"id": "GDP"}]})

    patch_httpx(monkeypatch, handler)
    source = FREDSource(credentials={"api_key": "demo"}, config={"series_ids": ["GDP"]})

    with pytest.raises(httpx.HTTPStatusError):
        read_all_streams(source)


# Bluesky


def _bluesky_handler(request: httpx.Request) -> httpx.Response:
    if request.url.params.get("actor") == "gone.bsky.test":
        return _json({"error": "InvalidRequest", "message": "Profile not found"}, 400)
    return _json({"feed": []})


def test_bluesky_records_a_missing_handle_and_syncs_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_httpx(monkeypatch, _bluesky_handler)
    source = BlueskySource(credentials={}, config={"handles": ["bsky.app", "gone.bsky.test"]})

    read_all_streams(source)

    assert _recorded(source) == [("Bluesky handle", "gone.bsky.test")]


def test_bluesky_fails_when_every_handle_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_httpx(monkeypatch, _bluesky_handler)
    source = BlueskySource(credentials={}, config={"handles": ["gone.bsky.test"]})

    with pytest.raises(BlueskyConfigError, match="gone.bsky.test"):
        read_all_streams(source)


def test_bluesky_other_400s_and_outages_still_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_httpx(monkeypatch, lambda request: _json({"message": "Invalid cursor"}, 400))
    source = BlueskySource(credentials={}, config={"handles": ["bsky.app"]})

    with pytest.raises(httpx.HTTPStatusError):
        read_all_streams(source)
    assert not source.skipped_items


# openFDA


def _openfda_handler(request: httpx.Request) -> httpx.Response:
    if "nosuchdrug" in request.url.params.get("search", "").lower():
        return _json({"error": {"code": "NOT_FOUND"}}, 404)
    return _json({"meta": {}, "results": []})


def test_openfda_records_a_drug_nothing_matched_and_syncs_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_httpx(monkeypatch, _openfda_handler)
    source = OpenFDASource(credentials={}, config={"drugs": ["semaglutide", "nosuchdrug"]})

    read_all_streams(source)

    assert _recorded(source) == [("openFDA drug", "nosuchdrug")]


def test_openfda_a_drug_matching_some_endpoints_is_not_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "/drug/event" in request.url.path:
            return _json({"error": {"code": "NOT_FOUND"}}, 404)
        return _json({"meta": {}, "results": []})

    patch_httpx(monkeypatch, handler)
    source = OpenFDASource(credentials={}, config={"drugs": ["semaglutide"]})

    read_all_streams(source)

    assert not source.skipped_items


def test_openfda_fails_when_no_drug_matched(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_httpx(monkeypatch, _openfda_handler)
    source = OpenFDASource(credentials={}, config={"drugs": ["nosuchdrug"]})

    with pytest.raises(OpenFDAConfigError, match="nosuchdrug"):
        read_all_streams(source)


@pytest.mark.parametrize("status", [429, 500])
def test_openfda_still_raises_on_rate_limit_and_server_errors(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    patch_httpx(
        monkeypatch,
        lambda request: httpx.Response(status, content=b"", headers=NO_RETRY_429_HEADERS),
    )
    source = OpenFDASource(credentials={}, config={"drugs": ["semaglutide"]})

    with pytest.raises(httpx.HTTPStatusError):
        read_all_streams(source)
    assert not source.skipped_items


# RSS and Atom

_GOOD_FEED = (
    b'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>t</title></feed>'
)


def _rss_source(*urls: str) -> RSSAtomSource:
    return RSSAtomSource(credentials={}, config={"seed_mode": "list", "feed_urls": list(urls)})


def _rss_handler(request: httpx.Request) -> httpx.Response:
    if "gone" in request.url.host:
        return httpx.Response(404, content=b"")
    if "moved" in request.url.host:
        return httpx.Response(410, content=b"")
    return httpx.Response(200, content=_GOOD_FEED)


def test_rss_records_gone_feeds_and_syncs_the_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_httpx(monkeypatch, _rss_handler)
    source = _rss_source("https://good.example.com/f", "https://gone.example.com/f")

    read_all_streams(source)

    assert _recorded(source) == [("feed", "https://gone.example.com/f")]


def test_rss_never_stores_a_feed_url_token(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_httpx(monkeypatch, _rss_handler)
    source = _rss_source(
        "https://good.example.com/f",
        "https://user:pw@gone.example.com/f?token=s3cret#frag",
        "https://gone.example.com/f?token=other",
    )

    read_all_streams(source)

    names = [item for _kind, item in _recorded(source)]
    assert len(names) == 2 and len(set(names)) == 2
    assert all(name.startswith("https://gone.example.com/f?[") for name in names)
    stored = " ".join(skipped.message for skipped in source.skipped_items)
    assert "s3cret" not in stored and "other" not in stored and "pw" not in stored


def test_rss_records_a_410_feed(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_httpx(monkeypatch, _rss_handler)
    source = _rss_source("https://good.example.com/f", "https://moved.example.com/f")

    read_all_streams(source)

    assert _recorded(source) == [("feed", "https://moved.example.com/f")]


def test_rss_fails_when_every_feed_is_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_httpx(monkeypatch, _rss_handler)
    source = _rss_source("https://gone.example.com/f")

    with pytest.raises(RSSAtomConfigError, match="gone.example.com"):
        read_all_streams(source)


def test_rss_records_a_private_address_it_refuses_to_fetch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_httpx(monkeypatch, _rss_handler)

    def resolve(host: str, *args: Any, **kwargs: Any) -> list[Any]:
        address = "10.0.0.5" if host == "internal.example.com" else "93.184.216.34"
        return [(socket.AF_INET, 0, 0, "", (address, 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    source = _rss_source("https://good.example.com/f", "https://internal.example.com/f")

    read_all_streams(source)

    assert _recorded(source) == [("feed", "https://internal.example.com/f")]


def test_rss_never_records_credentials_from_a_feed_url(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_httpx(monkeypatch, _rss_handler)
    source = _rss_source("https://good.example.com/f", "https://user:secret@gone.example.com/f")

    read_all_streams(source)

    assert all("secret" not in item.item for item in source.skipped_items)
    assert len(source.skipped_items) == 1


def test_rss_one_broken_site_is_recorded_and_the_other_feeds_sync(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each feed is its own site: an outage or an unreachable host at one site
    must not stop the feeds at the others."""

    def handler(request: httpx.Request) -> httpx.Response:
        if "down" in request.url.host:
            return httpx.Response(503, content=b"")
        if "offline" in request.url.host:
            raise httpx.ConnectError("unreachable", request=request)
        return httpx.Response(200, content=_GOOD_FEED)

    patch_httpx(monkeypatch, handler)
    source = _rss_source(
        "https://good.example.com/f",
        "https://down.example.com/f",
        "https://offline.example.com/f",
    )

    read_all_streams(source)

    assert {item for _kind, item in _recorded(source)} == {
        "https://down.example.com/f",
        "https://offline.example.com/f",
    }
    reasons = {item.item: item.reason for item in source.skipped_items}
    assert "HTTP 503" in reasons["https://down.example.com/f"]
    assert "could not reach" in reasons["https://offline.example.com/f"]
