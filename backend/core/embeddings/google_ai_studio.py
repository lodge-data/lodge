import asyncio
import logging

import httpx

from backend.core.connectors.sources.http_retry import async_httpx_request_with_retries
from backend.core.embeddings.base import EmbeddingProvider

logger = logging.getLogger(__name__)

#: Texts per batchEmbedContents request, the API's limit.
BATCH_SIZE = 100


class GoogleAIStudioEmbeddingProvider(EmbeddingProvider):
    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        dimensions: int,
        api_base: str | None = None,
    ):
        self._api_key = api_key
        self._model = model
        self._dimensions = dimensions
        self._api_base = _native_api_base(api_base)

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        async with httpx.AsyncClient(timeout=30.0) as client:
            for start in range(0, len(texts), BATCH_SIZE):
                vectors.extend(await self._embed_batch(client, texts[start : start + BATCH_SIZE]))
        return vectors

    async def embed_query(self, query: str) -> list[float]:
        return (await self.embed_texts([query]))[0]

    def dimension(self) -> int:
        return self._dimensions

    async def _embed_batch(self, client: httpx.AsyncClient, texts: list[str]) -> list[list[float]]:
        """One batchEmbedContents request for up to ``BATCH_SIZE`` texts.

        A funded batch is admitted and settled as one provider request, with
        the batch's counted tokens.
        """
        from backend.core.llm.config import AgentConfig
        from backend.core.llm.funded_client import admit, finish

        call = await asyncio.to_thread(
            admit,
            AgentConfig(
                api_key=self._api_key,
                base_url=self._api_base,
                model=self._model,
                provider="google_ai_studio",
            ),
            purpose="embedding",
        )
        api_base = _native_api_base(call.agent.base_url) if call else self._api_base
        headers = {"x-goog-api-key": call.agent.api_key if call else self._api_key}
        model_url = f"{api_base}/models/{self._model}"
        embed_body = {
            "requests": [
                {
                    "model": f"models/{self._model}",
                    "content": {"parts": [{"text": text}]},
                    "outputDimensionality": self._dimensions,
                }
                for text in texts
            ]
        }
        embed_url = f"{model_url}:batchEmbedContents"
        if call is None:
            return _vectors(await _post(client, embed_url, headers, embed_body), len(texts))
        # embedContent reports no token usage, so a funded call also counts the
        # same input. countTokens is free and runs alongside, adding no latency.
        count = asyncio.ensure_future(
            _post(
                client,
                f"{model_url}:countTokens",
                headers,
                {"contents": [{"parts": [{"text": text}]} for text in texts]},
            )
        )
        try:
            data = await _post(client, embed_url, headers, embed_body)
        except BaseException as exc:
            count.cancel()
            await asyncio.to_thread(finish, call, None, error=exc)
            raise
        counted: dict | Exception
        try:
            counted = await count
        except Exception as exc:
            counted = exc
        except BaseException:
            await asyncio.to_thread(finish, call, None)
            raise
        await asyncio.to_thread(finish, call, _usage(data, counted))
        return _vectors(data, len(texts))


async def _post(client: httpx.AsyncClient, url: str, headers: dict[str, str], body: dict) -> dict:
    response = await async_httpx_request_with_retries(
        client, "POST", url, headers=headers, json=body
    )
    response.raise_for_status()
    return response.json()


def _usage(data: dict, counted: dict | Exception) -> dict | None:
    """Input-token usage for a successful embedding, or None when unknown."""
    metadata = data.get("usageMetadata") or {}
    if "promptTokenCount" in metadata:
        return {
            "input_tokens": metadata["promptTokenCount"],
            "output_tokens": 0,
            "provider_usage": metadata,
        }
    if isinstance(counted, dict) and isinstance(counted.get("totalTokens"), int):
        return {
            "input_tokens": counted["totalTokens"],
            "output_tokens": 0,
            "provider_usage": {"countTokens": counted},
        }
    # The reservation stays held until an operator reconciles it.
    logger.warning("Gemini embedding token count unavailable; reservation retained: %r", counted)
    return None


def _vectors(data: dict, expected: int) -> list[list[float]]:
    embeddings = data.get("embeddings")
    if not isinstance(embeddings, list) or len(embeddings) != expected:
        returned = len(embeddings) if isinstance(embeddings, list) else "no"
        raise RuntimeError(
            f"Gemini batch embedding returned {returned} embeddings for {expected} texts"
        )
    vectors = []
    for embedding in embeddings:
        values = embedding.get("values") if isinstance(embedding, dict) else None
        if not isinstance(values, list):
            raise RuntimeError("Gemini embedding response did not include embedding values")
        vectors.append([float(value) for value in values])
    return vectors


def _native_api_base(api_base: str | None) -> str:
    base = (api_base or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    if base.endswith("/openai"):
        base = base[: -len("/openai")]
    return base
