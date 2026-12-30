"""ESPN connector: the egress call site, summaries and scoreboards. No test touches the network."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.espn import EspnSource
from backend.core.connectors.sources.espn import client as espn_client
from backend.core.connectors.sources.espn.client import (
    EspnApiError,
    EspnResponseError,
    ScoreboardEvent,
    authorize,
    fetch_scoreboard,
    fetch_summary,
)
from backend.core.connectors.sources.espn.game import EspnGameError
from backend.core.connectors.sources.espn.leagues import parse_league, scoreboard_url, summary_url
from backend.core.connectors.sources.espn.plays import plays_rows

pytestmark = pytest.mark.unit

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "espn"
EVENT = "400000001"
MEN = parse_league("basketball/mens-college-basketball")
WOMEN = parse_league("basketball/womens-college-basketball")
DAY = date(2026, 11, 5)


def _summary() -> dict[str, Any]:
    return json.loads((_FIXTURES / f"summary_{EVENT}.json").read_text())


def _result(
    status: int,
    payload: Any = None,
    *,
    truncated: bool = False,
    headers: dict[str, str] | None = None,
) -> SimpleNamespace:
    body = b"" if payload is None else json.dumps(payload).encode()
    return SimpleNamespace(
        status=status, body=body, headers=headers or {}, truncated=truncated, url=""
    )


# -- the egress call site -------------------------------------------------


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        (summary_url(EVENT, MEN), True),
        ("https://SITE.API.ESPN.COM/x", True),
        ("http://site.api.espn.com/x", False),
        ("https://site.api.espn.com.evil.example/x", False),
        ("https://www.espn.com/x", False),
        ("https://127.0.0.1/x", False),
    ],
)
def test_authorizer_allows_only_the_espn_api_host_over_https(url: str, allowed: bool) -> None:
    assert authorize(url) is allowed


def test_fetch_goes_through_egress_with_the_allowlist(monkeypatch) -> None:
    calls: list[dict[str, Any]] = []

    def fake_fetch(url: str, **kwargs: Any) -> SimpleNamespace:
        calls.append({"url": url, **kwargs})
        # The guard asks the authorizer about every hop; a redirect off
        # the ESPN host must be refused.
        assert kwargs["authorizer"](url) is True
        assert kwargs["authorizer"]("https://evil.example/summary") is False
        return _result(200, _summary())

    monkeypatch.setattr(espn_client, "egress_fetch", fake_fetch)
    url, payload = fetch_summary(EVENT, MEN, sleep=lambda _: None)

    assert url == summary_url(EVENT, MEN)
    assert calls[0]["url"] == summary_url(EVENT, MEN)
    assert calls[0]["authorizer"] is authorize
    assert len(plays_rows(EVENT, payload, MEN)) == 40


def test_unknown_event_is_an_explicit_game_error(monkeypatch) -> None:
    monkeypatch.setattr(espn_client, "egress_fetch", lambda url, **kw: _result(404, {"code": 404}))
    message = "no basketball/mens-college-basketball game with this event id"
    with pytest.raises(EspnGameError, match=message):
        fetch_summary("1", MEN, sleep=lambda _: None)
    with pytest.raises(EspnGameError, match="no basketball/womens-college-basketball game"):
        fetch_summary("1", WOMEN, sleep=lambda _: None)


def test_transient_statuses_and_transport_errors_are_retried(monkeypatch) -> None:
    answers: list[Any] = [httpx.ConnectError("boom"), _result(503), _result(200, _summary())]
    sleeps: list[float] = []

    def fake_fetch(url: str, **kwargs: Any) -> SimpleNamespace:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(espn_client, "egress_fetch", fake_fetch)
    _url, payload = fetch_summary(EVENT, MEN, sleep=sleeps.append)
    assert payload["plays"]
    assert sleeps == [1.0, 2.0]


def test_rate_limit_waits_as_long_as_espn_asks(monkeypatch) -> None:
    answers = [_result(429, headers={"Retry-After": "7"}), _result(200, _summary())]
    sleeps: list[float] = []
    monkeypatch.setattr(espn_client, "egress_fetch", lambda url, **kw: answers.pop(0))
    fetch_summary(EVENT, MEN, sleep=sleeps.append)
    assert sleeps == [7.0]


def test_rate_limit_asking_for_a_long_wait_fails_now(monkeypatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(
        espn_client,
        "egress_fetch",
        lambda url, **kw: _result(429, headers={"Retry-After": "600"}),
    )
    with pytest.raises(EspnApiError, match="HTTP 429"):
        fetch_summary(EVENT, MEN, sleep=sleeps.append)
    assert sleeps == []


def test_a_refusal_holds_every_request_then_asks_again(monkeypatch) -> None:
    monkeypatch.setattr(espn_client, "_HOLD", espn_client._Hold())
    now = [100.0]
    monkeypatch.setattr(espn_client.time, "monotonic", lambda: now[0])
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    answers = [_result(403), _result(403), _result(200, _summary()), _result(200, _summary())]
    monkeypatch.setattr(espn_client, "egress_fetch", lambda url, **kw: answers.pop(0))

    fetch_summary(EVENT, MEN, sleep=sleep)
    assert sleeps == [15.0, 60.0]
    fetch_summary(EVENT, MEN, sleep=sleep)
    assert sleeps == [15.0, 60.0]

    # Another request waits out a refusal it did not get itself.
    espn_client._HOLD.extend(60.0)
    answers.append(_result(200, _summary()))
    fetch_summary(EVENT, MEN, sleep=sleep)
    assert sleeps == [15.0, 60.0, 60.0]


def test_a_lasting_refusal_says_so_and_can_be_retried_later(monkeypatch) -> None:
    monkeypatch.setattr(espn_client, "_HOLD", espn_client._Hold())
    asked: list[str] = []
    monkeypatch.setattr(
        espn_client, "egress_fetch", lambda url, **kw: asked.append(url) or _result(403)
    )
    with pytest.raises(EspnApiError, match="HTTP 403.*refusing requests for now") as caught:
        fetch_summary(EVENT, MEN, sleep=lambda _: None)
    assert len(asked) == 4
    assert EspnSource.categorize_error(caught.value).kind == ConnectorErrorKind.RATE_LIMITED


def test_non_numeric_score_names_the_play(monkeypatch) -> None:
    payload = _summary()
    payload["plays"][2]["homeScore"] = "n/a"
    with pytest.raises(EspnGameError, match=r"homeScore is not a whole number \('n/a'\)"):
        plays_rows(EVENT, payload, MEN)


def test_persistent_upstream_failure_raises_status(monkeypatch) -> None:
    monkeypatch.setattr(espn_client, "egress_fetch", lambda url, **kw: _result(502))
    with pytest.raises(EspnApiError, match="HTTP 502"):
        fetch_summary(EVENT, MEN, sleep=lambda _: None)


def test_truncated_or_non_json_summary_is_an_error(monkeypatch) -> None:
    monkeypatch.setattr(
        espn_client, "egress_fetch", lambda url, **kw: _result(200, {}, truncated=True)
    )
    with pytest.raises(EspnGameError, match="byte limit"):
        fetch_summary(EVENT, MEN, sleep=lambda _: None)
    monkeypatch.setattr(
        espn_client,
        "egress_fetch",
        lambda url, **kw: SimpleNamespace(status=200, body=b"<html>", truncated=False),
    )
    with pytest.raises(EspnGameError, match="not JSON"):
        fetch_summary(EVENT, MEN, sleep=lambda _: None)


# -- scoreboards ------------------------------------------------------------


def _event(event_id: Any, completed: bool, detail: str = "Final") -> dict[str, Any]:
    return {"id": event_id, "status": {"type": {"completed": completed, "detail": detail}}}


def test_scoreboard_lists_every_game_of_the_day_with_its_status(monkeypatch) -> None:
    urls: list[str] = []

    def fake_fetch(url: str, **kwargs: Any) -> SimpleNamespace:
        urls.append(url)
        assert kwargs["authorizer"] is authorize
        return _result(200, {"events": [_event("401", True), _event(402, False, "Postponed")]})

    monkeypatch.setattr(espn_client, "egress_fetch", fake_fetch)
    events = fetch_scoreboard(MEN, DAY, "50", sleep=lambda _: None)

    assert urls == [scoreboard_url(MEN, DAY, "50")]
    assert events == [
        ScoreboardEvent("401", True, "Final"),
        ScoreboardEvent("402", False, "Postponed"),
    ]


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"leagues": []}, "lists no events"),
        ({"events": [_event("4&x=1", True)]}, "not an ESPN event id"),
        ({"events": [_event(None, True)]}, "has no id"),
        ({"events": [_event(str(n), True) for n in range(1000)]}, "the most one request returns"),
    ],
)
def test_scoreboard_that_cannot_be_read_whole_is_an_error(monkeypatch, payload, message) -> None:
    monkeypatch.setattr(espn_client, "egress_fetch", lambda url, **kw: _result(200, payload))
    with pytest.raises(EspnResponseError, match=message):
        fetch_scoreboard(MEN, DAY, None, sleep=lambda _: None)


def test_unknown_league_scoreboard_names_the_league(monkeypatch) -> None:
    monkeypatch.setattr(espn_client, "egress_fetch", lambda url, **kw: _result(404))
    league = parse_league("basketball/no-such-league")
    with pytest.raises(EspnResponseError, match="no league 'basketball/no-such-league'"):
        fetch_scoreboard(league, DAY, None, sleep=lambda _: None)
