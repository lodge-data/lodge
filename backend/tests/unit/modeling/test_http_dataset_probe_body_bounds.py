"""The dataset reachability probe never decodes more of a body than it reports."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from backend.core.connectors.sources.http_dataset import connection_probe
from backend.core.connectors.sources.http_dataset.auth import DatasetAuth
from backend.core.connectors.sources.http_dataset.connection_probe import probe_dataset
from backend.core.connectors.sources.http_dataset.refusal import BODY_LIMIT
from backend.tests.support.decompression_bomb import (
    PEAK_BUDGET_BYTES,
    bomb_response,
    traced_peak,
)

pytestmark = pytest.mark.unit

_URL = "https://data.example.com/export.csv"


def _route_clients(monkeypatch: pytest.MonkeyPatch, handler: Any) -> list[httpx.Request]:
    """Serve the probe's ``httpx.Client`` from ``handler``; return the requests it sent."""
    sent: list[httpx.Request] = []
    real_client = httpx.Client

    def recording_handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return handler(request)

    def client(*args: Any, **kwargs: Any) -> httpx.Client:
        kwargs["transport"] = httpx.MockTransport(recording_handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(connection_probe.httpx, "Client", client)
    return sent


def _probe() -> None:
    probe_dataset(
        _URL,
        auth=DatasetAuth(host="data.example.com"),
        browser_compatible=False,
        timeout=10.0,
        max_download_bytes=1024,
        validate_url=lambda value: value,
    )


def test_a_refused_probe_reports_a_gzip_bomb_body_within_the_body_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _route_clients(
        monkeypatch,
        lambda request: bomb_response(request, asynchronous=False, status_code=401),
    )

    outcome, peak = traced_peak(_probe)

    assert isinstance(outcome, httpx.HTTPStatusError)
    assert outcome.response.status_code == 401
    assert f"(first {BODY_LIMIT:,} bytes)" in str(outcome)
    assert peak < PEAK_BUDGET_BYTES, f"peak {peak} bytes"


def test_an_answered_probe_does_not_read_a_gzip_bomb_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = _route_clients(
        monkeypatch,
        lambda request: bomb_response(request, asynchronous=False, status_code=200),
    )

    outcome, peak = traced_peak(_probe)

    assert outcome is None
    assert peak < PEAK_BUDGET_BYTES, f"peak {peak} bytes"
    assert sent[0].headers["range"] == "bytes=0-0"
    assert sent[0].headers["accept-encoding"] == "gzip, deflate"


def test_a_refused_probe_shows_a_short_body_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    _route_clients(
        monkeypatch,
        lambda request: httpx.Response(403, content=b'{"error": "key expired"}'),
    )

    with pytest.raises(httpx.HTTPStatusError) as refused:
        _probe()

    assert str(refused.value) == '403 Forbidden from data.example.com: {"error": "key expired"}'
