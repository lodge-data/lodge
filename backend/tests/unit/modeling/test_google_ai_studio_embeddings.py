"""Google embedding request fidelity and funding attribution."""

from __future__ import annotations

import uuid
from unittest.mock import Mock

import httpx
import pytest

from backend.core.embeddings.google_ai_studio import GoogleAIStudioEmbeddingProvider
from backend.core.llm import funded_client
from backend.core.llm.config import AgentConfig
from backend.modules.metering.ai_funding import FundedCall

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
@pytest.mark.parametrize("customer_funded", [False, True])
async def test_google_embeddings_preserve_inputs_and_use_selected_key(monkeypatch, customer_funded):
    import json

    provider = GoogleAIStudioEmbeddingProvider(
        api_key="platform",
        model="gemini-embedding-001",
        dimensions=3072,
    )
    agent = AgentConfig(
        api_key="customer", base_url=None, model="gemini-embedding-001", provider="google_ai_studio"
    )
    call = FundedCall(uuid.uuid4(), uuid.uuid4(), "customer", agent) if customer_funded else None
    monkeypatch.setattr(funded_client, "admit", Mock(return_value=call))
    finish = Mock()
    monkeypatch.setattr(funded_client, "finish", finish)
    text = "complete input " * 1000
    requests = []

    def transport(request):
        requests.append(request)
        if request.url.path.endswith(":countTokens"):
            return httpx.Response(200, json={"totalTokens": 3000})
        # The real embedContent response carries no usage metadata.
        return httpx.Response(200, json={"embeddings": [{"values": [0.1, 0.2, 0.3]}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        values = await provider._embed_batch(client, [text])
    assert values == [[0.1, 0.2, 0.3]]
    embed_requests = [r for r in requests if r.url.path.endswith(":batchEmbedContents")]
    assert len(embed_requests) == 1
    request = embed_requests[0]
    assert (
        str(request.url)
        == "https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-001:batchEmbedContents"
    )
    assert request.headers["x-goog-api-key"] == ("customer" if customer_funded else "platform")
    assert json.loads(request.content) == {
        "requests": [
            {
                "model": "models/gemini-embedding-001",
                "content": {"parts": [{"text": text}]},
                "outputDimensionality": 3072,
            }
        ]
    }
    if customer_funded:
        finish.assert_called_once_with(
            call,
            {
                "input_tokens": 3000,
                "output_tokens": 0,
                "provider_usage": {"countTokens": {"totalTokens": 3000}},
            },
        )
        count = next(r for r in requests if r.url.path.endswith(":countTokens"))
        assert count.headers["x-goog-api-key"] == "customer"
        assert json.loads(count.content) == {"contents": [{"parts": [{"text": text}]}]}
    else:
        finish.assert_not_called()
        assert len(requests) == 1


def _funded(monkeypatch):
    agent = AgentConfig(
        api_key="funded", base_url=None, model="gemini-embedding-001", provider="google_ai_studio"
    )
    call = FundedCall(uuid.uuid4(), uuid.uuid4(), "lodge", agent)
    monkeypatch.setattr(funded_client, "admit", Mock(return_value=call))
    finish = Mock()
    monkeypatch.setattr(funded_client, "finish", finish)
    provider = GoogleAIStudioEmbeddingProvider(
        api_key="platform", model="gemini-embedding-001", dimensions=3
    )
    return provider, call, finish


@pytest.mark.asyncio
async def test_reported_usage_metadata_wins_over_counted_tokens(monkeypatch):
    provider, call, finish = _funded(monkeypatch)

    def transport(request):
        if request.url.path.endswith(":countTokens"):
            return httpx.Response(200, json={"totalTokens": 9})
        return httpx.Response(
            200,
            json={"embeddings": [{"values": [1.0]}], "usageMetadata": {"promptTokenCount": 7}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        await provider._embed_batch(client, ["text"])
    finish.assert_called_once_with(
        call,
        {"input_tokens": 7, "output_tokens": 0, "provider_usage": {"promptTokenCount": 7}},
    )


@pytest.mark.asyncio
async def test_failed_token_count_keeps_the_reservation(monkeypatch):
    provider, call, finish = _funded(monkeypatch)

    def transport(request):
        if request.url.path.endswith(":countTokens"):
            return httpx.Response(503, json={"error": "unavailable"})
        return httpx.Response(200, json={"embeddings": [{"values": [1.0]}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        assert await provider._embed_batch(client, ["text"]) == [[1.0]]
    finish.assert_called_once_with(call, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 403, 429])
async def test_refused_embedding_settles_at_zero(monkeypatch, status):
    provider, call, finish = _funded(monkeypatch)

    def transport(request):
        if request.url.path.endswith(":countTokens"):
            return httpx.Response(200, json={"totalTokens": 4})
        # A long Retry-After makes the helper return the 429 instead of sleeping.
        return httpx.Response(status, headers={"Retry-After": "86400"}, json={"error": "x"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        with pytest.raises(httpx.HTTPStatusError) as raised:
            await provider._embed_batch(client, ["text"])
    finish.assert_called_once_with(call, None, error=raised.value)
    assert funded_client.refusal_usage(raised.value) == {
        "input_tokens": 0,
        "output_tokens": 0,
        "provider_rejection": {"status": status},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        lambda request: httpx.Response(500, json={"error": "server"}),
        lambda request: (_ for _ in ()).throw(httpx.ReadTimeout("slow", request=request)),
    ],
    ids=["server_error", "timeout"],
)
async def test_unknown_embedding_outcome_keeps_the_reservation(monkeypatch, failure):
    provider, call, finish = _funded(monkeypatch)

    def transport(request):
        if request.url.path.endswith(":countTokens"):
            return httpx.Response(200, json={"totalTokens": 4})
        return failure(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        with pytest.raises(httpx.HTTPError) as raised:
            await provider._embed_batch(client, ["text"])
    finish.assert_called_once_with(call, None, error=raised.value)
    assert funded_client.refusal_usage(raised.value) is None


@pytest.mark.asyncio
async def test_embed_texts_sends_batches_of_one_hundred_in_order(monkeypatch):
    import json

    monkeypatch.setattr(funded_client, "admit", Mock(return_value=None))
    provider = GoogleAIStudioEmbeddingProvider(
        api_key="platform", model="gemini-embedding-001", dimensions=1
    )
    sizes = []

    def handler(request):
        body = json.loads(request.content)["requests"]
        sizes.append(len(body))
        return httpx.Response(
            200,
            json={
                "embeddings": [
                    {"values": [float(item["content"]["parts"][0]["text"])]} for item in body
                ]
            },
        )

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    texts = [str(index) for index in range(250)]
    vectors = await provider.embed_texts(texts)
    assert sizes == [100, 100, 50]
    assert vectors == [[float(index)] for index in range(250)]


@pytest.mark.asyncio
async def test_a_short_batch_response_is_refused(monkeypatch):
    monkeypatch.setattr(funded_client, "admit", Mock(return_value=None))
    provider = GoogleAIStudioEmbeddingProvider(
        api_key="platform", model="gemini-embedding-001", dimensions=1
    )

    def transport(request):
        return httpx.Response(200, json={"embeddings": [{"values": [1.0]}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        with pytest.raises(RuntimeError, match="1 embeddings for 2 texts"):
            await provider._embed_batch(client, ["a", "b"])
