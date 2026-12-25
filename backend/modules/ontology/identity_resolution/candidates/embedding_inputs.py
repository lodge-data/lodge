"""Exact rendered fields, source references, and bounded embedding batch splitting."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol, cast

from backend.models.knowledge.entities import Entity

EMBEDDING_PROPERTY_VALUE_CHAR_LIMIT = 2048


@dataclass(frozen=True)
class EmbeddingBatch:
    """Exact inference custody aligned with every returned entity vector."""

    vectors: list[list[float]]
    inference_request_ids: list[uuid.UUID]

    def __post_init__(self) -> None:
        if len(self.vectors) != len(self.inference_request_ids):
            raise ValueError(
                "Embedding vectors and inference receipts must have identical cardinality"
            )
        if any(not isinstance(identifier, uuid.UUID) for identifier in self.inference_request_ids):
            raise ValueError("Each embedding vector requires an exact inference request UUID")


EmbedTexts = Callable[[list[str]], list[list[float]] | EmbeddingBatch]
logger = logging.getLogger(__name__)


class _SourceAwareEmbedder(Protocol):
    def __call__(self, texts: list[str], *, source_refs: list[dict]) -> EmbeddingBatch: ...


_FATAL_CLIENT_STATUSES = frozenset({401, 403, 404})
_NON_RETRYABLE_SINGLETON_STATUSES = frozenset({400, 422})


def _error_status_code(error: Exception) -> int | None:
    code = getattr(error, "status_code", None)
    if isinstance(code, int):
        return code
    response = getattr(error, "response", None)
    resp_code = getattr(response, "status_code", None)
    return resp_code if isinstance(resp_code, int) else None


def _payload_capacity_rejection(error: Exception) -> bool:
    if getattr(error, "status_code", None) == 413:
        return True
    # The execution API preserves the exact provider failure as its cause.
    from backend.modules.modeling.azure_container_apps import AzureInferenceRequestError
    from backend.modules.modeling.errors import ModelInferenceError

    return (
        isinstance(error, ModelInferenceError)
        and error.code == "azure_inference_failed"
        and isinstance(error.__cause__, AzureInferenceRequestError)
        and error.__cause__.status_code == 413
    )


def embed_texts_adaptively(
    embed_texts: EmbedTexts,
    texts: list[str],
    *,
    source_refs: list[dict] | None = None,
    split_retry_delay: float = 2.0,
    singleton_retry_delays: Sequence[float] = (1.0, 2.0, 4.0, 8.0),
    sleep: Callable[[float], None] = time.sleep,
) -> list[list[float]] | EmbeddingBatch:
    """Keep exact input/ref alignment; M2 retries only a smaller capacity-bound batch."""
    if source_refs is not None and len(source_refs) != len(texts):
        raise ValueError("Embedding inputs and source references must have identical cardinality")
    if not texts:
        return [] if source_refs is None else EmbeddingBatch([], [])
    try:
        if source_refs is not None:
            batch = cast(_SourceAwareEmbedder, embed_texts)(texts, source_refs=source_refs)
            if not isinstance(batch, EmbeddingBatch) or len(batch.vectors) != len(texts):
                raise ValueError("Entity embedding results require aligned inference receipts")
            return batch
        return embed_texts(texts)
    except Exception as initial_error:
        status_code = _error_status_code(initial_error)
        if status_code in _FATAL_CLIENT_STATUSES:
            raise
        if source_refs is not None:
            if not _payload_capacity_rejection(initial_error) or len(texts) == 1:
                raise
        elif len(texts) == 1:
            if status_code in _NON_RETRYABLE_SINGLETON_STATUSES:
                raise
            for delay in singleton_retry_delays:
                logger.warning(
                    "embedding provider rejected one input after its internal retries; "
                    "retrying after %.1fs",
                    delay,
                )
                sleep(delay)
                try:
                    return embed_texts(texts)
                except Exception as retry_error:
                    if _error_status_code(retry_error) in (
                        _FATAL_CLIENT_STATUSES | _NON_RETRYABLE_SINGLETON_STATUSES
                    ):
                        raise
                    continue
            raise initial_error
        midpoint = len(texts) // 2
        delay = split_retry_delay if source_refs is None else 0
        logger.warning(
            "embedding provider rejected a batch of %d inputs; retrying as %d and %d after %.1fs",
            len(texts),
            midpoint,
            len(texts) - midpoint,
            delay,
        )
        if delay:
            sleep(delay)
        left = embed_texts_adaptively(
            embed_texts,
            texts[:midpoint],
            source_refs=None if source_refs is None else source_refs[:midpoint],
            split_retry_delay=split_retry_delay,
            singleton_retry_delays=singleton_retry_delays,
            sleep=sleep,
        )
        right = embed_texts_adaptively(
            embed_texts,
            texts[midpoint:],
            source_refs=None if source_refs is None else source_refs[midpoint:],
            split_retry_delay=split_retry_delay,
            singleton_retry_delays=singleton_retry_delays,
            sleep=sleep,
        )
        if source_refs is not None:
            if not isinstance(left, EmbeddingBatch) or not isinstance(right, EmbeddingBatch):
                raise ValueError("Entity embedding results require aligned inference receipts")
            return EmbeddingBatch(
                left.vectors + right.vectors,
                left.inference_request_ids + right.inference_request_ids,
            )
        if isinstance(left, EmbeddingBatch) or isinstance(right, EmbeddingBatch):
            raise ValueError("Text-only embedding results must remain vectors")
        return left + right


def render_entity_input(
    *,
    canonical_name: str,
    entity_type: str,
    aliases: list[str] | None,
    properties: dict[str, object] | None,
) -> tuple[str, list[str]]:
    """Return the unchanged identity projection and only the JSON fields it consumed."""
    selected = {
        key: value
        for key, value in sorted((properties or {}).items())
        if isinstance(value, (str, int, float))
        and not key.startswith("__")
        and len(str(value)) <= EMBEDDING_PROPERTY_VALUE_CHAR_LIMIT
    }
    alias_text = ", ".join(sorted(aliases or []))
    property_text = "; ".join(f"{key}={value}" for key, value in selected.items())
    return f"{canonical_name} | {entity_type} | {alias_text} | {property_text}", list(selected)


def render_entity_for_embedding(entity: Entity) -> str:
    rendered, _ = render_entity_input(
        canonical_name=entity.canonical_name,
        entity_type=entity.entity_type,
        aliases=entity.aliases,
        properties=entity.properties,
    )
    return rendered
