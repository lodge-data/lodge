import base64
import io
import json
import logging
import math
import struct

from backend.config import settings
from backend.core.embeddings.base import BatchEmbeddingJob, EmbeddingProvider
from backend.core.llm.customer_endpoint_client import async_openai

logger = logging.getLogger(__name__)

#: Input-token limit of OpenAI's embedding models (also served by Azure OpenAI).
#: The API rejects a longer input outright instead of truncating it.
_OPENAI_EMBEDDING_MAX_INPUT_TOKENS = {
    "text-embedding-3-large": 8191,
    "text-embedding-3-small": 8191,
    "text-embedding-ada-002": 8191,
}
#: The tokenizer those models count with.
_OPENAI_EMBEDDING_ENCODING = "cl100k_base"


def _embedding_token_limit(model: str) -> int | None:
    """Resolve the input-token limit for OpenAI and Azure OpenAI embedding models."""
    normalized = (model or "").strip().lower()
    if normalized in _OPENAI_EMBEDDING_MAX_INPUT_TOKENS:
        return _OPENAI_EMBEDDING_MAX_INPUT_TOKENS[normalized]
    for known, limit in _OPENAI_EMBEDDING_MAX_INPUT_TOKENS.items():
        if known in normalized:
            return limit
    return None


def _fit_to_input_limit(texts: list[str], model: str) -> list[str]:
    """Cut each input to the model's token limit (used by 1:1 OpenAI Batch JSONL)."""
    limit = _embedding_token_limit(model)
    if limit is None:
        return texts
    import tiktoken

    encoding = tiktoken.get_encoding(_OPENAI_EMBEDDING_ENCODING)
    fitted: list[str] = []
    for text in texts:
        tokens = encoding.encode(text, disallowed_special=())
        if len(tokens) <= limit:
            fitted.append(text)
            continue
        logger.info(
            "embedding input of %d tokens cut to the %s limit of %d", len(tokens), model, limit
        )
        fitted.append(encoding.decode(tokens[:limit]))
    return fitted


def _chunk_texts_to_limit(
    texts: list[str], model: str
) -> tuple[list[str], list[list[tuple[int, int]]]]:
    """Split oversized inputs into contiguous token-bounded chunks with zero truncation.

    Returns ``(chunk_texts, groups)`` where ``groups[i]`` lists ``(chunk_index, token_count)``
    pairs belonging to ``texts[i]``. Inputs within the limit pass through unchanged.
    """
    limit = _embedding_token_limit(model)
    if limit is None:
        return texts, [[(idx, 1)] for idx in range(len(texts))]
    import tiktoken

    encoding = tiktoken.get_encoding(_OPENAI_EMBEDDING_ENCODING)
    chunk_texts: list[str] = []
    groups: list[list[tuple[int, int]]] = []
    for text in texts:
        tokens = encoding.encode(text, disallowed_special=())
        if len(tokens) <= limit:
            groups.append([(len(chunk_texts), max(1, len(tokens)))])
            chunk_texts.append(text)
            continue
        slices: list[tuple[int, int]] = []
        for start in range(0, len(tokens), limit):
            piece = tokens[start : start + limit]
            slices.append((len(chunk_texts), len(piece)))
            chunk_texts.append(encoding.decode(piece))
        logger.info(
            "embedding input of %d tokens split into %d chunks for %s (limit %d)",
            len(tokens),
            len(slices),
            model,
            limit,
        )
        groups.append(slices)
    return chunk_texts, groups


def _pool_chunk_vectors(
    chunk_vectors: list[list[float]], groups: list[list[tuple[int, int]]]
) -> list[list[float]]:
    """Combine chunk vectors via token-length-weighted L2-normalized mean pooling."""
    pooled: list[list[float]] = []
    for slices in groups:
        if len(slices) == 1:
            pooled.append(chunk_vectors[slices[0][0]])
            continue
        dims = len(chunk_vectors[slices[0][0]])
        acc = [0.0] * dims
        total_weight = 0.0
        for chunk_idx, weight in slices:
            vec = chunk_vectors[chunk_idx]
            for dim_idx in range(dims):
                acc[dim_idx] += vec[dim_idx] * weight
            total_weight += weight
        if total_weight > 0:
            acc = [v / total_weight for v in acc]
        norm = math.sqrt(sum(v * v for v in acc))
        if norm > 0:
            acc = [v / norm for v in acc]
        pooled.append(acc)
    return pooled


def _decode_embedding(value: list[float] | str, dimensions: int) -> list[float]:
    if not isinstance(value, str):
        return value
    try:
        raw = base64.b64decode(value, validate=True)
    except ValueError as exc:
        raise ValueError("Embedding provider returned invalid base64") from exc
    expected_bytes = dimensions * 4
    if len(raw) != expected_bytes:
        raise ValueError(f"Embedding provider returned {len(raw)} bytes; expected {expected_bytes}")
    return list(struct.unpack(f"<{dimensions}f", raw))


class OpenAIEmbeddingProvider(EmbeddingProvider):
    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        dimensions: int | None = None,
        base_url: str | None = None,
        expected_artifact_sha256: str | None = None,
        provider: str = "openai",
    ):
        if not api_key:
            from backend.modules.metering.customer_ai import refuse_platform_ai

            refuse_platform_ai("embedding")
        self._client = async_openai(
            api_key=api_key or settings.openai_api_key,
            base_url=base_url,
        )
        self._provider = provider
        self._model = model or settings.openai_embedding_model
        self._dimensions = dimensions or settings.openai_embedding_dimensions
        self._expected_artifact_sha256 = (
            expected_artifact_sha256.lower() if expected_artifact_sha256 else None
        )

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        from backend.core.embeddings.funding import create_embeddings
        from backend.core.llm.config import AgentConfig

        chunk_texts, groups = _chunk_texts_to_limit(texts, self._model)
        response = await create_embeddings(
            self._client,
            agent=AgentConfig(
                api_key=self._client.api_key,
                base_url=str(self._client.base_url),
                model=self._model,
                provider=self._provider,
            ),
            input=chunk_texts,
            model=self._model,
            dimensions=self._dimensions,
            encoding_format="base64",
        )
        if self._expected_artifact_sha256:
            actual_artifact = getattr(response, "artifact_sha256", None)
            if actual_artifact != self._expected_artifact_sha256:
                raise ValueError(
                    "Embedding provider artifact mismatch: "
                    f"expected={self._expected_artifact_sha256}, actual={actual_artifact}"
                )

        # Meter the call. Embeddings only expose total_tokens (no
        # prompt/completion split), so we attribute all of it to the
        # input column — the Usage page sums both anyway.
        total_tokens = getattr(response.usage, "total_tokens", 0) or 0
        if total_tokens > 0:
            from backend.core.ops.token_usage import record_usage_background
            from backend.core.ops.usage_introspection import usage_is_accounted

            record_usage_background(
                provider=self._provider,
                model_id=self._model,
                input_tokens=total_tokens,
                output_tokens=0,
                already_accounted=usage_is_accounted(response.usage),
            )

        sorted_data = sorted(response.data, key=lambda e: e.index)
        chunk_vectors = [
            _decode_embedding(item.embedding, self._dimensions) for item in sorted_data
        ]
        return _pool_chunk_vectors(chunk_vectors, groups)

    async def embed_query(self, query: str) -> list[float]:
        results = await self.embed_texts([query])
        return results[0]

    def dimension(self) -> int:
        return self._dimensions

    # ------------------------------------------------------------------
    # Batch embedding (OpenAI Batch API -- 50% cheaper, async processing)
    # ------------------------------------------------------------------

    def supports_batch(self) -> bool:
        return self._provider == "openai" and not self._expected_artifact_sha256

    async def submit_batch(self, texts: list[str], custom_ids: list[str]) -> BatchEmbeddingJob:
        if not self.supports_batch():
            raise NotImplementedError("This embedding provider does not support OpenAI batches")
        from backend.core.embeddings.batch_funding import submit_funded_batch
        from backend.core.llm.config import AgentConfig

        return await submit_funded_batch(
            AgentConfig(
                api_key=self._client.api_key,
                base_url=str(self._client.base_url),
                model=self._model,
                provider=self._provider,
            ),
            self._client,
            texts,
            custom_ids,
            self._submit_batch,
        )

    async def _submit_batch(
        self,
        texts: list[str],
        custom_ids: list[str],
        *,
        client,
        funding_admission_id: str | None = None,
    ) -> BatchEmbeddingJob:
        """Submit embedding requests as an OpenAI Batch API job.

        Writes a JSONL file with one request per line, uploads it,
        and creates a batch. Max 50,000 requests per batch.
        """
        if len(texts) != len(custom_ids):
            raise ValueError("texts and custom_ids must have the same length")
        if len(texts) > 50_000:
            raise ValueError(
                f"OpenAI batch limit is 50,000 requests per batch (got {len(texts)}). "
                "The pipeline should split large sets before calling submit_batch."
            )

        # Build JSONL content
        lines = []
        for cid, text in zip(custom_ids, _fit_to_input_limit(texts, self._model)):
            line = json.dumps(
                {
                    "custom_id": cid,
                    "method": "POST",
                    "url": "/v1/embeddings",
                    "body": {
                        "model": self._model,
                        "input": text,
                        "encoding_format": "float",
                        "dimensions": self._dimensions,
                    },
                }
            )
            lines.append(line)
        jsonl_content = "\n".join(lines).encode()

        # Upload input file
        input_file = await client.files.create(
            file=("batch_embeddings.jsonl", io.BytesIO(jsonl_content)),
            purpose="batch",
        )
        logger.info(
            "Uploaded batch input file %s (%d requests, %d bytes)",
            input_file.id,
            len(texts),
            len(jsonl_content),
        )

        # Create batch
        batch = await client.batches.create(
            input_file_id=input_file.id,
            endpoint="/v1/embeddings",
            completion_window="24h",
            metadata={"lodge_admission_id": funding_admission_id} if funding_admission_id else None,
        )
        logger.info("Created batch %s (status=%s)", batch.id, batch.status)

        return BatchEmbeddingJob(
            job_id=batch.id,
            provider=self._provider,
            total_requests=len(texts),
            status=batch.status,
        )

    async def poll_batch(self, job: BatchEmbeddingJob) -> BatchEmbeddingJob:
        """Check current status of an OpenAI batch job."""
        from backend.core.embeddings.batch_funding import batch_client, settle_terminal_batch

        async with batch_client(self._client, job) as (client, call):
            batch = await client.batches.retrieve(job.job_id)
            if batch.status in {"failed", "cancelled", "expired"}:
                await settle_terminal_batch(client, call, batch)

        job.status = batch.status
        if batch.output_file_id:
            job.output_file_id = batch.output_file_id
        if batch.status == "completed":
            job.status = "complete"
        elif batch.status in {"failed", "cancelled", "expired"}:
            job.status = "failed"
            job.error = f"Batch {batch.status}"
            errors = batch.errors
            if errors and errors.data:
                job.error = "; ".join(e.message for e in errors.data if e.message)

        counts = batch.request_counts
        if counts:
            job.completed_requests = counts.completed
            logger.info(
                "Batch %s: %s (completed=%d, failed=%d, total=%d)",
                job.job_id,
                batch.status,
                counts.completed or 0,
                counts.failed or 0,
                counts.total or 0,
            )
        return job

    async def retrieve_batch_results(self, job: BatchEmbeddingJob) -> dict[str, list[float]]:
        """Download and parse the results of a completed batch.

        Returns a dict mapping custom_id -> embedding vector.
        """
        if not job.output_file_id:
            raise ValueError(f"Batch {job.job_id} has no output file")

        from backend.core.embeddings.batch_funding import batch_client, settle_batch

        async with batch_client(self._client, job) as (client, call):
            content = await client.files.content(job.output_file_id)
            raw = content.read()
        entries = [json.loads(line) for line in raw.decode().splitlines() if line.strip()]
        await settle_batch(
            call,
            entries,
            job.completed_requests if job.completed_requests is not None else job.total_requests,
        )

        results: dict[str, list[float]] = {}
        for entry in entries:
            cid = entry["custom_id"]
            response = entry.get("response", {})
            body = response.get("body", {})
            data = body.get("data", [])
            if data:
                results[cid] = data[0]["embedding"]
            else:
                logger.warning("No embedding in batch result for %s", cid)

        logger.info("Retrieved %d embeddings from batch %s", len(results), job.job_id)
        return results
