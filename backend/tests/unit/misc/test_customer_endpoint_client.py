"""Model calls to a customer's endpoint refuse answers from private addresses."""

from __future__ import annotations

import httpx
import openai
import pytest
import respx
from lodge_egress import AsyncGuardedTransport, EgressError, GuardedTransport

from backend.core.io.http_body import (
    AsyncBoundedBodyTransport,
    BodyTooLargeError,
    BoundedBodyTransport,
)
from backend.core.llm import customer_endpoint_client
from backend.tests.support.decompression_bomb import (
    PEAK_BUDGET_BYTES,
    async_traced_peak,
    bomb_response,
    traced_peak,
)


class _PeerStream:
    def __init__(self, address: str) -> None:
        self._address = address

    def get_extra_info(self, name: str) -> object:
        return (self._address, 443) if name == "server_addr" else None


def _handler(peer: str):
    def _handle(_request: httpx.Request) -> httpx.Response:
        response = httpx.Response(200, json={"data": []})
        response.extensions["network_stream"] = _PeerStream(peer)
        return response

    return _handle


def _scope(monkeypatch: pytest.MonkeyPatch, *, customer_only: bool) -> None:
    monkeypatch.setattr(
        customer_endpoint_client, "customer_endpoint_in_scope", lambda: customer_only
    )


def test_funded_workspaces_keep_the_sdk_default_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _scope(monkeypatch, customer_only=False)

    assert customer_endpoint_client.async_openai_http_client() is None
    assert customer_endpoint_client.sync_openai_http_client() is None


@pytest.mark.parametrize("peer", ["10.0.0.5", "127.0.0.1", "169.254.169.254", ""])
def test_sync_customer_client_refuses_a_private_or_unknown_peer(
    monkeypatch: pytest.MonkeyPatch, peer: str
) -> None:
    _scope(monkeypatch, customer_only=True)
    client = customer_endpoint_client.sync_openai_http_client()
    assert client is not None
    client._transport = httpx.MockTransport(_handler(peer))

    with pytest.raises(EgressError):
        client.get("https://rebinding.example/v1/models")


def test_sync_customer_client_accepts_a_public_peer(monkeypatch: pytest.MonkeyPatch) -> None:
    _scope(monkeypatch, customer_only=True)
    client = customer_endpoint_client.sync_openai_http_client()
    assert client is not None
    client._transport = httpx.MockTransport(_handler("34.120.0.10"))

    assert client.get("https://provider.example/v1/models").status_code == 200


@pytest.mark.asyncio
async def test_async_customer_client_refuses_a_private_peer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _scope(monkeypatch, customer_only=True)
    client = customer_endpoint_client.async_openai_http_client()
    assert client is not None
    client._transport = httpx.MockTransport(_handler("10.0.0.5"))

    with pytest.raises(EgressError):
        await client.get("https://rebinding.example/v1/models")


def test_sdk_client_carries_the_guarded_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    _scope(monkeypatch, customer_only=True)

    sdk = customer_endpoint_client.async_openai(
        api_key="sk-own", base_url="https://provider.example/v1"
    )

    hooks = sdk._client.event_hooks["response"]
    assert len(hooks) == 1


def test_customer_clients_dial_through_the_guarded_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The guarded transport refuses a private address before connecting, so
    # neither the prompt nor the key reaches one. The peer hook is the second
    # check, and the bounded transport around it caps every decoded body.
    _scope(monkeypatch, customer_only=True)

    sync_client = customer_endpoint_client.sync_openai_http_client()
    async_client = customer_endpoint_client.async_openai_http_client()

    assert sync_client is not None and async_client is not None
    assert isinstance(sync_client._transport, BoundedBodyTransport)
    assert isinstance(sync_client._transport._transport, GuardedTransport)
    assert isinstance(async_client._transport, AsyncBoundedBodyTransport)
    assert isinstance(async_client._transport._transport, AsyncGuardedTransport)
    sdk = customer_endpoint_client.async_openai(
        api_key="sk-own", base_url="https://provider.example/v1"
    )
    assert isinstance(sdk._client._transport._transport, AsyncGuardedTransport)


_PROVIDER = "https://provider.example/v1"
_TEST_MODEL_LIMIT = 512 * 1024
_TEST_FILE_LIMIT = 1024 * 1024


def _public_bomb(*, asynchronous: bool):
    def _handle(request: httpx.Request) -> httpx.Response:
        response = bomb_response(
            request, asynchronous=asynchronous, headers={"content-type": "application/json"}
        )
        response.extensions["network_stream"] = _PeerStream("34.120.0.10")
        return response

    return _handle


def _lower_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    # A read holds up to twice its limit (chunks, then the joined body), so the
    # production caps are lowered here to fit the 8 MiB peak budget.
    monkeypatch.setattr(customer_endpoint_client, "MODEL_RESPONSE_MAX_BYTES", _TEST_MODEL_LIMIT)
    monkeypatch.setattr(customer_endpoint_client, "FILE_CONTENT_MAX_BYTES", _TEST_FILE_LIMIT)


def test_sync_sdk_call_refuses_a_gzip_bomb_within_bounded_memory(
    monkeypatch: pytest.MonkeyPatch, mock_httpx: respx.MockRouter
) -> None:
    _scope(monkeypatch, customer_only=True)
    _lower_limits(monkeypatch)
    bomb = _public_bomb(asynchronous=False)
    answers = iter([_handler("34.120.0.10"), bomb])
    mock_httpx.get(f"{_PROVIDER}/models").mock(side_effect=lambda request: next(answers)(request))
    sdk = customer_endpoint_client.sync_openai(api_key="sk-own", base_url=_PROVIDER)
    # One ordinary call first, so the SDK's lazy imports are not traced.
    sdk.with_options(max_retries=0).models.list()

    outcome, peak = traced_peak(lambda: sdk.with_options(max_retries=0).models.list())

    assert peak < PEAK_BUDGET_BYTES, peak
    assert isinstance(outcome, openai.APIConnectionError)
    assert isinstance(outcome.__cause__, BodyTooLargeError)
    assert f"the {_TEST_MODEL_LIMIT}-byte limit" in str(outcome.__cause__)


async def test_async_sdk_call_refuses_a_gzip_bomb_within_bounded_memory(
    monkeypatch: pytest.MonkeyPatch, mock_httpx: respx.MockRouter
) -> None:
    _scope(monkeypatch, customer_only=True)
    _lower_limits(monkeypatch)
    mock_httpx.post(f"{_PROVIDER}/embeddings").mock(side_effect=_public_bomb(asynchronous=True))
    sdk = customer_endpoint_client.async_openai(api_key="sk-own", base_url=_PROVIDER)

    outcome, peak = await async_traced_peak(
        lambda: sdk.with_options(max_retries=0).embeddings.create(
            model="embed-test", input=["hello"]
        )
    )

    assert peak < PEAK_BUDGET_BYTES, peak
    assert isinstance(outcome, openai.APIConnectionError)
    assert isinstance(outcome.__cause__, BodyTooLargeError)
    assert f"the {_TEST_MODEL_LIMIT}-byte limit" in str(outcome.__cause__)


async def test_batch_output_download_uses_the_file_content_limit(
    monkeypatch: pytest.MonkeyPatch, mock_httpx: respx.MockRouter
) -> None:
    _scope(monkeypatch, customer_only=True)
    _lower_limits(monkeypatch)
    mock_httpx.get(f"{_PROVIDER}/files/file-out/content").mock(
        side_effect=_public_bomb(asynchronous=True)
    )
    sdk = customer_endpoint_client.async_openai(api_key="sk-own", base_url=_PROVIDER)

    outcome, peak = await async_traced_peak(
        lambda: sdk.with_options(max_retries=0).files.content("file-out")
    )

    assert peak < PEAK_BUDGET_BYTES, peak
    assert isinstance(outcome, openai.APIConnectionError)
    assert f"the {_TEST_FILE_LIMIT}-byte limit" in str(outcome.__cause__)


def test_customer_client_keeps_the_sdk_connection_limits_and_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _scope(monkeypatch, customer_only=True)

    client = customer_endpoint_client.async_openai_http_client()

    assert client is not None
    assert client.timeout == openai.DEFAULT_TIMEOUT
    pool = client._transport._transport._pool
    assert pool._max_connections == openai.DEFAULT_CONNECTION_LIMITS.max_connections
    assert (
        pool._max_keepalive_connections
        == openai.DEFAULT_CONNECTION_LIMITS.max_keepalive_connections
    )
