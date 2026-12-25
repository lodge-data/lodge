"""A refused dataset request reports what the host said, and keys paste cleanly.

KenPom answers 401 for a missing key and for an invalid one alike. Reporting
only the status showed "401 Unauthorized" on a connection marked revoked, and
the person who pasted the key could not tell why it failed.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

import backend.core.connectors.sources.http_dataset.source as http_dataset_source
from backend.core.connectors.sources.http_dataset.auth import build_dataset_auth
from backend.core.connectors.sources.http_dataset.refusal import BODY_LIMIT, refusal_error
from backend.core.connectors.sources.http_dataset.source import HttpDatasetSource

_URL = "https://kenpom.com/api.php?endpoint=ratings&y=2027"


def _kenpom(monkeypatch: pytest.MonkeyPatch, key: str) -> HttpDatasetSource:
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    return HttpDatasetSource(
        {"api_key": key},
        {
            "dataset_url": _URL,
            "data_format": "json",
            "output_table_name": "kenpom_ratings",
            "primary_key": ["TeamName"],
            "auth_type": "bearer",
        },
    )


async def _read(source: HttpDatasetSource, handler: Any) -> BaseException:
    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient

    def client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(http_dataset_source.httpx, "AsyncClient", client)
        stream = source.streams()[0]
        with pytest.raises(httpx.HTTPStatusError) as refused:
            async for _record in stream.read_records("full_refresh", {}):
                pass
    return refused.value


async def test_a_refused_key_reports_what_the_host_said(monkeypatch: pytest.MonkeyPatch) -> None:
    source = _kenpom(monkeypatch, "jordans-key")
    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.headers.get("authorization", ""))
        return httpx.Response(401, json={"error": "Unauthorized: Invalid API key"})

    refused = await _read(source, handler)
    error = source.categorize_error(refused)

    assert sent == ["Bearer jordans-key"]
    assert error.kind == "auth_revoked"
    assert error.message is not None
    assert "kenpom.com" in error.message
    assert "Invalid API key" in error.message
    assert "jordans-key" not in error.message


async def test_a_pasted_bearer_prefix_is_not_sent_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    source = _kenpom(monkeypatch, "  Bearer jordans-key \n")
    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.headers.get("authorization", ""))
        return httpx.Response(401, json={"error": "Unauthorized: Invalid API key"})

    await _read(source, handler)

    assert sent == ["Bearer jordans-key"]


def test_a_long_refusal_says_it_shows_only_the_start() -> None:
    request = httpx.Request("GET", _URL)
    response = httpx.Response(403, request=request)
    body = b"x" * (BODY_LIMIT + 10)

    error = refusal_error(response, body, lambda text: text)

    assert f"(first {BODY_LIMIT:,} bytes)" in str(error)
    assert str(error).startswith("403 Forbidden from kenpom.com: ")


def test_a_refusal_never_carries_a_query_key() -> None:
    auth = build_dataset_auth(
        {"auth_type": "api_key_query", "auth_query_param": "key"},
        {"api_key": "secret-key"},
        dataset_url=_URL,
    )
    request = httpx.Request("GET", auth.url_for(_URL))
    response = httpx.Response(401, request=request)

    error = refusal_error(response, b'{"error": "bad key secret-key"}', auth.redact)

    assert "secret-key" not in str(error)


def test_a_refusal_never_carries_a_header_key_the_host_echoed() -> None:
    auth = build_dataset_auth({"auth_type": "bearer"}, {"api_key": "jordans-key"}, dataset_url=_URL)
    request = httpx.Request("GET", _URL)
    response = httpx.Response(401, request=request)

    error = refusal_error(response, b'{"error": "key jordans-key is not valid"}', auth.redact)

    assert "jordans-key" not in str(error)
    assert "***" in str(error)
