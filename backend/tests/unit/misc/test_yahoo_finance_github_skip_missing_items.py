"""Yahoo Finance and GitHub skip one missing item and keep syncing the rest."""

from __future__ import annotations

import json

import httpx
import pytest

from backend.core.connectors.sources.github import GitHubConfigError, GitHubSource
from backend.core.connectors.sources.yahoo_finance import (
    YahooFinanceConfigError,
    YahooFinanceSource,
)
from backend.tests.unit.misc.skip_missing_items_helpers import (
    NO_RETRY_429_HEADERS,
    patch_httpx,
    read_all_streams,
)

pytestmark = pytest.mark.unit


def _chart() -> bytes:
    return json.dumps(
        {
            "chart": {
                "result": [
                    {
                        "timestamp": [1_777_800_000],
                        "indicators": {
                            "quote": [
                                {
                                    "open": [1.0],
                                    "high": [2.0],
                                    "low": [0.5],
                                    "close": [1.5],
                                    "volume": [10],
                                }
                            ]
                        },
                    }
                ]
            }
        }
    ).encode()


def _yahoo(*tickers: str) -> YahooFinanceSource:
    return YahooFinanceSource(credentials={}, config={"tickers": list(tickers)})


def _yahoo_handler(missing: set[str], other_status: int | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        ticker = request.url.path.rsplit("/", 1)[-1]
        if ticker in missing:
            return httpx.Response(404, content=b"{}")
        if other_status is not None and ticker == "BAD":
            return httpx.Response(other_status, content=b"{}", headers=NO_RETRY_429_HEADERS)
        return httpx.Response(200, content=_chart())

    return handler


def test_yahoo_skips_a_missing_ticker_and_syncs_the_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_httpx(monkeypatch, _yahoo_handler({"GONE"}))
    source = _yahoo("AAPL", "GONE", "MSFT")

    records = read_all_streams(source)

    assert {r.data["ticker"] for r in records} == {"AAPL", "MSFT"}
    skipped = list(source.skipped_items)
    assert [(s.kind, s.item) for s in skipped] == [("Yahoo Finance ticker", "GONE")]
    assert "remove it" in skipped[0].reason


def test_yahoo_fails_when_every_ticker_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_httpx(monkeypatch, _yahoo_handler({"GONE", "OLD"}))
    source = _yahoo("GONE", "OLD")

    with pytest.raises(YahooFinanceConfigError, match="GONE, OLD"):
        read_all_streams(source)


@pytest.mark.parametrize("status", [401, 429, 500, 503])
def test_yahoo_raises_on_auth_rate_limit_and_server_errors(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    patch_httpx(monkeypatch, _yahoo_handler(set(), other_status=status))
    source = _yahoo("AAPL", "BAD")

    with pytest.raises(httpx.HTTPStatusError):
        read_all_streams(source)
    assert not source.skipped_items


def test_yahoo_check_names_the_missing_ticker(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_httpx(monkeypatch, _yahoo_handler({"GONE"}))

    ok, reason = _yahoo("GONE").check_connection()

    assert ok is False
    assert reason is not None and "GONE" in reason


def test_yahoo_check_passes_when_only_one_ticker_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_httpx(monkeypatch, _yahoo_handler({"GONE"}))

    assert _yahoo("GONE", "AAPL").check_connection() == (True, None)


def _github(*repos: str) -> GitHubSource:
    return GitHubSource(
        credentials={"personal_access_token": "token"}, config={"repos": list(repos)}
    )


def _issue(number: int) -> dict:
    return {
        "number": number,
        "title": "t",
        "state": "open",
        "user": {"login": "u"},
        "body": "b",
        "comments": 0,
        "labels": [],
        "assignees": [],
        "created_at": "2026-05-19T09:00:00Z",
        "updated_at": "2026-05-19T10:00:00Z",
        "closed_at": None,
        "html_url": f"https://github.com/o/r/issues/{number}",
    }


def _github_handler(statuses: dict[str, tuple[int, bytes]]):
    def handler(request: httpx.Request) -> httpx.Response:
        repo = "/".join(request.url.path.split("/")[2:4])
        status, body = statuses.get(repo, (200, json.dumps([_issue(1)]).encode()))
        return httpx.Response(status, content=body, headers=NO_RETRY_429_HEADERS)

    return handler


@pytest.mark.parametrize("status", [403, 404])
def test_github_skips_a_hidden_repo_and_syncs_the_rest(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    patch_httpx(monkeypatch, _github_handler({"o/gone": (status, b'{"message":"Not Found"}')}))
    source = _github("o/live", "o/gone")

    records = read_all_streams(source)

    assert {r.data["repo"] for r in records} == {"o/live"}
    assert [(s.kind, s.item) for s in source.skipped_items] == [("GitHub repository", "o/gone")]


def test_github_fails_when_every_repo_is_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    gone = (404, b"{}")
    patch_httpx(monkeypatch, _github_handler({"o/a": gone, "o/b": gone}))

    with pytest.raises(GitHubConfigError, match="o/a, o/b"):
        read_all_streams(_github("o/a", "o/b"))


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (401, b'{"message":"Bad credentials"}'),
        (403, b'{"message":"API rate limit exceeded"}'),
        (403, b'{"message":"You have triggered an abuse detection mechanism"}'),
        (429, b"{}"),
        (500, b"{}"),
        (502, b"{}"),
    ],
)
def test_github_raises_on_auth_rate_limit_and_server_errors(
    monkeypatch: pytest.MonkeyPatch, status: int, body: bytes
) -> None:
    patch_httpx(monkeypatch, _github_handler({"o/bad": (status, body)}))
    source = _github("o/live", "o/bad")

    with pytest.raises(httpx.HTTPStatusError):
        read_all_streams(source)
    assert not source.skipped_items


def test_github_raises_on_network_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    patch_httpx(monkeypatch, handler)

    with pytest.raises(httpx.ConnectError):
        read_all_streams(_github("o/live"))


def test_github_raises_on_a_malformed_body(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_httpx(monkeypatch, _github_handler({"o/bad": (200, b'{"not":"a list"}')}))

    with pytest.raises(ValueError, match="o/bad"):
        read_all_streams(_github("o/bad"))
