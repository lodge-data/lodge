"""The model-catalog fetch caps the decoded body, not the compressed one."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

import backend.core.llm.registry_fetch as registry_fetch
from backend.tests.support.decompression_bomb import (
    PEAK_BUDGET_BYTES,
    bomb_response,
    traced_peak,
)

pytestmark = pytest.mark.unit


def test_catalog_fetch_refuses_a_gzip_bomb_without_decoding_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accept_encodings: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        accept_encodings.append(request.headers.get("accept-encoding"))
        return bomb_response(request, asynchronous=False)

    real_client = httpx.Client

    def client(*args: Any, **kwargs: Any) -> httpx.Client:
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    cap = 1024 * 1024
    monkeypatch.setattr(httpx, "Client", client)
    monkeypatch.setattr(registry_fetch, "_CATALOG_RESPONSE_MAX_BYTES", cap)

    outcome, peak = traced_peak(
        lambda: registry_fetch._fetch_catalog_json("https://example.com/catalog.json")
    )

    assert isinstance(outcome, RuntimeError)
    assert f"exceeded {cap} bytes" in str(outcome)
    assert peak < PEAK_BUDGET_BYTES
    assert accept_encodings == ["gzip, deflate"]
