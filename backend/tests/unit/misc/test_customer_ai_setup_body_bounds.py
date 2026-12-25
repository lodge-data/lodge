"""The custom AI endpoint probe never decodes a hostile endpoint's whole body."""

from __future__ import annotations

import httpx
import pytest
import respx

from backend.modules.metering import customer_ai_setup
from backend.tests.support.decompression_bomb import (
    PEAK_BUDGET_BYTES,
    bomb_response,
    traced_peak,
)

pytestmark = pytest.mark.unit

_BASE = "https://models.provider.example/v1"


class _PublicPeer:
    def get_extra_info(self, name: str) -> object:
        return ("34.120.0.10", 443) if name == "server_addr" else None


def _from_public_peer(response: httpx.Response) -> httpx.Response:
    response.extensions["network_stream"] = _PublicPeer()
    return response


def test_models_probe_refuses_a_gzip_bomb_within_bounded_memory(
    mock_httpx: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A read holds up to twice its limit (chunks, then the joined body), so the
    # 4 MiB production cap is lowered here to fit the 8 MiB peak budget.
    monkeypatch.setattr(customer_ai_setup, "_TEST_RESPONSE_MAX_BYTES", 1024 * 1024)
    mock_httpx.get(f"{_BASE}/models").mock(
        side_effect=lambda request: _from_public_peer(
            bomb_response(request, asynchronous=False, headers={"content-type": "application/json"})
        )
    )

    outcome, peak = traced_peak(lambda: customer_ai_setup._test_chat("custom", "sk-own", _BASE))

    assert peak < PEAK_BUDGET_BYTES, peak
    assert isinstance(outcome, customer_ai_setup.AISetupError)
    assert str(outcome) == (f"The provider returned a response larger than {1024 * 1024} bytes.")


def test_models_probe_reads_a_normal_models_list(mock_httpx: respx.MockRouter) -> None:
    mock_httpx.get(f"{_BASE}/models").mock(
        side_effect=lambda _request: _from_public_peer(
            httpx.Response(200, json={"data": [{"id": "model-a"}]})
        )
    )

    customer_ai_setup._test_chat("custom", "sk-own", _BASE)
