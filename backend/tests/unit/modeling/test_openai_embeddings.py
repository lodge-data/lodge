import asyncio
import base64
import struct
from types import SimpleNamespace

import pytest

from backend.core.embeddings.openai import (
    OpenAIEmbeddingProvider,
    _decode_embedding,
    _fit_to_input_limit,
)


def test_decode_embedding_accepts_float_vectors() -> None:
    assert _decode_embedding([0.25, -0.5], 2) == [0.25, -0.5]


def test_decode_embedding_decodes_little_endian_float32() -> None:
    encoded = base64.b64encode(struct.pack("<2f", 0.25, -0.5)).decode("ascii")

    assert _decode_embedding(encoded, 2) == [0.25, -0.5]


def test_decode_embedding_rejects_wrong_dimension() -> None:
    encoded = base64.b64encode(struct.pack("<f", 0.25)).decode("ascii")

    with pytest.raises(ValueError, match="expected 8"):
        _decode_embedding(encoded, 2)


def test_served_embedding_rejects_an_unpinned_artifact_response() -> None:
    class FakeEmbeddings:
        async def create(self, **_kwargs):
            return SimpleNamespace(
                artifact_sha256="b" * 64,
                usage=SimpleNamespace(total_tokens=0),
                data=[SimpleNamespace(index=0, embedding=[1.0, 0.0])],
            )

    provider = OpenAIEmbeddingProvider.__new__(OpenAIEmbeddingProvider)
    provider._client = SimpleNamespace(
        embeddings=FakeEmbeddings(), api_key="test", base_url="https://api.openai.com/v1"
    )
    provider._provider = "openai"
    provider._model = "encoder-v2"
    provider._dimensions = 2
    provider._expected_artifact_sha256 = "a" * 64

    with pytest.raises(ValueError, match="artifact mismatch"):
        asyncio.run(provider.embed_texts(["one"]))


def test_artifact_digest_is_normalized_before_comparison() -> None:
    provider = OpenAIEmbeddingProvider(
        api_key="test-key",
        model="encoder-v2",
        dimensions=2,
        expected_artifact_sha256="A" * 64,
    )

    assert provider._expected_artifact_sha256 == "a" * 64


def test_artifact_pin_cannot_bypass_request_funding(monkeypatch) -> None:
    from unittest.mock import AsyncMock, Mock

    from backend.core.embeddings import funding
    from backend.modules.metering.admission import AdmissionRefused

    admission = Mock(side_effect=AdmissionRefused("ai_cost_microusd"))
    monkeypatch.setattr(funding, "admit", admission)
    transport = AsyncMock()
    provider = OpenAIEmbeddingProvider.__new__(OpenAIEmbeddingProvider)
    provider._client = SimpleNamespace(
        embeddings=SimpleNamespace(create=transport),
        api_key="test",
        base_url="https://api.openai.com/v1",
    )
    provider._provider = "openai"
    provider._model = "encoder-v2"
    provider._dimensions = 2
    provider._expected_artifact_sha256 = "a" * 64
    with pytest.raises(AdmissionRefused):
        asyncio.run(provider.embed_texts(["complete input"]))
    transport.assert_not_awaited()
    admission.assert_called_once()


def _cl100k_tokens(text: str) -> int:
    import tiktoken

    return len(tiktoken.get_encoding("cl100k_base").encode(text))


def test_an_input_over_the_model_limit_is_cut_to_the_limit_keeping_its_start() -> None:
    long_text = "Coach Jane Smith " + "visited the facility again " * 3000

    (fitted,) = _fit_to_input_limit([long_text], "text-embedding-3-large")

    assert _cl100k_tokens(long_text) > 8191
    assert _cl100k_tokens(fitted) <= 8191
    assert fitted.startswith("Coach Jane Smith visited")


def test_inputs_within_the_limit_and_unknown_models_pass_through_unchanged() -> None:
    long_text = "word " * 9000

    assert _fit_to_input_limit(["short"], "text-embedding-3-small") == ["short"]
    assert _fit_to_input_limit([long_text], "encoder-v2") == [long_text]


def test_embed_texts_sends_inputs_fitted_to_the_model_limit(monkeypatch) -> None:
    from backend.core.embeddings import funding

    sent: dict = {}

    class FakeEmbeddings:
        async def create(self, **kwargs):
            sent.update(kwargs)
            return SimpleNamespace(
                usage=SimpleNamespace(total_tokens=0),
                data=[
                    SimpleNamespace(index=i, embedding=[1.0, 0.0])
                    for i in range(len(kwargs["input"]))
                ],
            )

    monkeypatch.setattr(funding, "admit", lambda *_args, **_kwargs: None)
    provider = OpenAIEmbeddingProvider.__new__(OpenAIEmbeddingProvider)
    provider._client = SimpleNamespace(
        embeddings=FakeEmbeddings(),
        api_key="test",
        base_url="https://example-ai.services.ai.azure.com/openai/v1",
    )
    provider._provider = "azure_openai"
    provider._model = "text-embedding-3-large"
    provider._dimensions = 2
    provider._expected_artifact_sha256 = None

    vectors = asyncio.run(provider.embed_texts(["short", "token " * 9000]))

    assert len(vectors) == 2
    assert sent["input"][0] == "short"
    assert _cl100k_tokens(sent["input"][1]) <= 8191
    # Oversized text is split into token-bounded chunks rather than truncated.
    assert len(sent["input"]) == 3
    assert _cl100k_tokens(sent["input"][2]) <= 8191


def test_embed_texts_pools_oversized_chunks_without_truncation_for_azure_deployments(
    monkeypatch,
) -> None:
    import math

    from backend.core.embeddings import funding

    sent_inputs: list[str] = []

    class FakeEmbeddings:
        async def create(self, **kwargs):
            sent_inputs.extend(kwargs["input"])
            # First chunk points along x, second chunk points along y.
            basis = ([1.0, 0.0], [0.0, 1.0])
            return SimpleNamespace(
                usage=SimpleNamespace(total_tokens=0),
                data=[
                    SimpleNamespace(index=i, embedding=basis[i % 2])
                    for i in range(len(kwargs["input"]))
                ],
            )

    monkeypatch.setattr(funding, "admit", lambda *_args, **_kwargs: None)
    provider = OpenAIEmbeddingProvider.__new__(OpenAIEmbeddingProvider)
    provider._client = SimpleNamespace(
        embeddings=FakeEmbeddings(),
        api_key="test",
        base_url="https://example-ai.services.ai.azure.com/openai/v1",
    )
    provider._provider = "azure_openai"
    provider._model = "azure/text-embedding-3-large-eastus"
    provider._dimensions = 2
    provider._expected_artifact_sha256 = None

    long_text = "alpha " * 8200 + "TAIL_MARKER_PRESERVED"
    (vector,) = asyncio.run(provider.embed_texts([long_text]))

    assert len(sent_inputs) == 2
    assert "TAIL_MARKER_PRESERVED" in sent_inputs[1]
    assert all(_cl100k_tokens(chunk) <= 8191 for chunk in sent_inputs)
    # Pooled vector combines both chunks and is L2-normalized.
    assert vector[0] > 0.0 and vector[1] > 0.0
    assert math.isclose(math.hypot(vector[0], vector[1]), 1.0, rel_tol=1e-6)
