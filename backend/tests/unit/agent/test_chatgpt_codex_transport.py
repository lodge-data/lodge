"""Retry behavior for the ChatGPT Codex Responses transport."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from backend.core.llm import chatgpt_codex


class _SyncClient:
    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes = outcomes
        self.calls = 0

    def post(self, *args: Any, **kwargs: Any) -> httpx.Response:
        outcome = self.outcomes[self.calls]
        self.calls += 1
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class _AsyncClient(_SyncClient):
    async def post(self, *args: Any, **kwargs: Any) -> httpx.Response:
        return super().post(*args, **kwargs)


def _response(status_code: int, *, retry_after: str | None = None) -> httpx.Response:
    headers = {"retry-after": retry_after} if retry_after is not None else {}
    request = httpx.Request("POST", "https://chatgpt.com/backend-api/codex/responses")
    return httpx.Response(status_code, request=request, headers=headers)


@pytest.fixture(autouse=True)
def _auth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        chatgpt_codex,
        "load_chatgpt_codex_auth",
        lambda: chatgpt_codex.ChatGPTCodexAuth("access", "refresh", "account"),
    )


def test_sync_transport_retries_protocol_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    request = httpx.Request("POST", "https://chatgpt.com/backend-api/codex/responses")
    client = _SyncClient([httpx.RemoteProtocolError("reset", request=request), _response(200)])
    sleeps: list[float] = []
    monkeypatch.setattr(chatgpt_codex.time, "sleep", sleeps.append)

    response = chatgpt_codex._post_with_current_auth(client, {"input": []})

    assert response.status_code == 200
    assert client.calls == 2
    assert sleeps == [chatgpt_codex.CHATGPT_CODEX_RETRY_BASE_SECONDS]


def test_sync_transport_retries_retryable_status(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _SyncClient([_response(429, retry_after="2.5"), _response(200)])
    sleeps: list[float] = []
    monkeypatch.setattr(chatgpt_codex.time, "sleep", sleeps.append)

    response = chatgpt_codex._post_with_current_auth(client, {"input": []})

    assert response.status_code == 200
    assert sleeps == [2.5]


def test_sync_transport_does_not_retry_bad_request(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _SyncClient([_response(400)])
    monkeypatch.setattr(chatgpt_codex.time, "sleep", lambda _: pytest.fail("unexpected retry"))

    with pytest.raises(httpx.HTTPStatusError):
        chatgpt_codex._post_with_current_auth(client, {"input": []})

    assert client.calls == 1


@pytest.mark.anyio
async def test_async_transport_retries_protocol_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    request = httpx.Request("POST", "https://chatgpt.com/backend-api/codex/responses")
    client = _AsyncClient([httpx.RemoteProtocolError("reset", request=request), _response(200)])
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr(chatgpt_codex.asyncio, "sleep", fake_sleep)

    response = await chatgpt_codex._async_post_with_current_auth(client, {"input": []})

    assert response.status_code == 200
    assert client.calls == 2
    assert sleeps == [chatgpt_codex.CHATGPT_CODEX_RETRY_BASE_SECONDS]


@pytest.mark.anyio
async def test_stream_error_includes_bounded_redacted_provider_detail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LODGE_DIAGNOSTIC_TOKEN", "sensitive-provider-token")
    response = httpx.Response(
        400,
        request=httpx.Request("POST", "https://chatgpt.com/backend-api/codex/responses"),
        json={
            "error": {
                "message": (
                    "No tool output found for function call call-missing. "
                    "token=sensitive-provider-token"
                ),
                "type": "invalid_request_error",
                "code": "invalid_function_call",
            }
        },
    )

    with pytest.raises(httpx.HTTPStatusError) as caught:
        await chatgpt_codex._raise_for_status_with_detail(response)

    assert "No tool output found for function call call-missing." in str(caught.value)
    assert "invalid_function_call" in str(caught.value)
    assert "sensitive-provider-token" not in str(caught.value)
    assert "[REDACTED:LODGE_DIAGNOSTIC_TOKEN]" in str(caught.value)


def test_long_retry_after_is_honored_verbatim(monkeypatch: pytest.MonkeyPatch) -> None:
    """A quota window longer than our backoff ceiling must be waited out.

    Regression for the 2026-07-22 loss: the delay was clamped to an 8s ceiling,
    so every attempt fired back inside the window the provider had told us to
    sit out, the budget was spent in ~15s, and 645 documents failed with their
    source PDFs intact.
    """

    client = _SyncClient([_response(429, retry_after="90"), _response(200)])
    sleeps: list[float] = []
    monkeypatch.setattr(chatgpt_codex.time, "sleep", sleeps.append)

    response = chatgpt_codex._post_with_current_auth(client, {"input": []})

    assert response.status_code == 200
    assert sleeps == [90.0], "provider Retry-After must not be clamped downward"


def test_retry_after_beyond_cap_stops_retrying(monkeypatch: pytest.MonkeyPatch) -> None:
    """Past the sanity cap, stop cleanly instead of retrying too early."""

    client = _SyncClient([_response(429, retry_after="99999")])
    monkeypatch.setattr(chatgpt_codex.time, "sleep", lambda _: pytest.fail("unexpected retry"))

    with pytest.raises(httpx.HTTPStatusError):
        chatgpt_codex._post_with_current_auth(client, {"input": []})

    assert client.calls == 1


def test_malformed_retry_after_falls_back_to_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _SyncClient([_response(429, retry_after="soon"), _response(200)])
    sleeps: list[float] = []
    monkeypatch.setattr(chatgpt_codex.time, "sleep", sleeps.append)

    response = chatgpt_codex._post_with_current_auth(client, {"input": []})

    assert response.status_code == 200
    assert sleeps == [chatgpt_codex.CHATGPT_CODEX_RETRY_BASE_SECONDS]


def test_backoff_ceiling_covers_a_quota_window() -> None:
    """The exponential ladder must be able to outlast a real quota window."""

    delays = [
        chatgpt_codex._retry_delay_seconds(None, attempt=attempt)
        for attempt in range(1, chatgpt_codex.CHATGPT_CODEX_MAX_ATTEMPTS + 1)
    ]

    assert sum(delays) >= 60.0, f"total backoff {sum(delays)}s is too short for a quota window"
    assert max(delays) <= chatgpt_codex.CHATGPT_CODEX_RETRY_MAX_SECONDS


def test_cumulative_retry_budget_bounds_worker_occupancy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retry-After is provider-controlled; the total wait must stay bounded.

    Capping a single wait is not enough — repeated near-cap values would park a
    worker (and its shared extraction slot) far longer than any real quota
    window.
    """

    near_cap = str(int(chatgpt_codex.CHATGPT_CODEX_MAX_RETRY_AFTER_SECONDS) - 1)
    client = _SyncClient([_response(429, retry_after=near_cap)] * 6)
    sleeps: list[float] = []
    monkeypatch.setattr(chatgpt_codex.time, "sleep", sleeps.append)

    with pytest.raises(httpx.HTTPStatusError):
        chatgpt_codex._post_with_current_auth(client, {"input": []})

    assert sum(sleeps) <= chatgpt_codex.CHATGPT_CODEX_TOTAL_RETRY_BUDGET_SECONDS
    assert client.calls < chatgpt_codex.CHATGPT_CODEX_MAX_ATTEMPTS, (
        "the budget should cut retries short of the attempt limit"
    )
