"""HTTP compaction never decodes a hostile provider's whole body."""

from __future__ import annotations

import httpx
import pytest
import respx

from backend.core.agent.loop import responses_compaction
from backend.tests.support.decompression_bomb import (
    PEAK_BUDGET_BYTES,
    async_traced_peak,
    bomb_response,
)

pytestmark = pytest.mark.unit

_URL = "https://models.provider.example/v1/responses/compact"
_TEST_LIMIT_BYTES = 1024 * 1024


async def test_compaction_refuses_a_gzip_bomb_within_bounded_memory(
    mock_httpx: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A read holds up to twice its limit (chunks, then the joined body), so the
    # production cap is lowered here to fit the 8 MiB peak budget.
    monkeypatch.setattr(responses_compaction, "COMPACTION_RESPONSE_MAX_BYTES", _TEST_LIMIT_BYTES)
    mock_httpx.post(_URL).mock(
        side_effect=lambda request: bomb_response(
            request, asynchronous=True, headers={"content-type": "application/json"}
        )
    )

    outcome, peak = await async_traced_peak(
        lambda: responses_compaction.compact_over_http(url=_URL, headers={}, payload={})
    )

    assert peak < PEAK_BUDGET_BYTES, peak
    assert isinstance(outcome, httpx.HTTPError)
    assert f"larger than the {_TEST_LIMIT_BYTES}-byte limit" in str(outcome)


async def test_compaction_reads_a_normal_snapshot(mock_httpx: respx.MockRouter) -> None:
    snapshot = {"type": "compaction", "encrypted_content": "opaque"}
    mock_httpx.post(_URL).mock(
        return_value=httpx.Response(200, json={"output": [snapshot], "usage": {"input_tokens": 3}})
    )

    result = await responses_compaction.compact_over_http(url=_URL, headers={}, payload={})

    assert result.output == [snapshot]
    assert result.usage == {"input_tokens": 3}
