"""Model ranking and embedding dimension helpers for LLM dispatch."""

from __future__ import annotations

import re
from typing import Callable

from backend.config import settings
from backend.models.pipelines.llm_models import LLMModel

_GPT_VERSION_RE = re.compile(r"^gpt-(\d+)(?:\.(\d+))?(?:-(.+))?$", re.IGNORECASE)

# Within the same GPT major.minor generation, prefer the fast general tier,
# then flagship coding/reasoning tiers, then base/pro, then smaller/specialized
# variants. Comparing (-major, -minor) first ensures every newly released
# generation automatically outranks older ones without updating a static map.
_CODEX_TIER_RANK: dict[str, int] = {
    "luna": 0,
    "sol": 1,
    "terra": 2,
    "astra": 3,
    "": 4,
    "pro": 5,
    "mini": 6,
    "nano": 7,
    "codex": 8,
    "codex-spark": 9,
}

_KNOWN_EMBEDDING_DIMENSIONS: dict[tuple[str, str], int] = {
    ("openai", "text-embedding-3-small"): 1536,
    ("openai", "text-embedding-3-large"): 3072,
    ("google_ai_studio", "gemini-embedding-001"): 3072,
}

_EMBEDDING_PREFERENCE: dict[tuple[str, str], int] = {
    ("google_ai_studio", "gemini-embedding-001"): 0,
    ("openai", "text-embedding-3-small"): 1,
    ("openai", "text-embedding-3-large"): 2,
}


def codex_model_rank(model_id: str) -> tuple[int, int, int, int, str]:
    """Sort key that puts the newest GPT generation first, then tier."""
    match = _GPT_VERSION_RE.match(model_id.strip())
    if match is None:
        return (1, 0, 0, 100, model_id)
    major = int(match.group(1))
    minor = int(match.group(2) or 0)
    tier = (match.group(3) or "").lower()
    return (0, -major, -minor, _CODEX_TIER_RANK.get(tier, 50), model_id)


def preferred_codex_agent_row(rows: list[LLMModel]) -> LLMModel | None:
    """The Codex model the platform agent defaults to among ``rows``."""
    if not rows:
        return None
    return min(rows, key=lambda row: codex_model_rank(row.model_id))


def embedding_dimensions(row: LLMModel) -> int:
    if row.embedding_dimensions:
        return row.embedding_dimensions
    return _KNOWN_EMBEDDING_DIMENSIONS.get(
        (row.provider, row.model_id), settings.openai_embedding_dimensions
    )


def preferred_embedding_row(
    rows: list[LLMModel],
    *,
    is_available: Callable[[LLMModel], bool],
) -> LLMModel | None:
    embeddings = [row for row in rows if row.supports_embedding and is_available(row)]
    if not embeddings:
        return None
    return sorted(
        embeddings,
        key=lambda row: (
            _EMBEDDING_PREFERENCE.get((row.provider, row.model_id), 100),
            row.provider,
            row.model_id,
        ),
    )[0]


def background_provider_rank(row: LLMModel) -> tuple[int, str]:
    if row.provider == "openai":
        return (0, row.provider)
    return (2 if row.provider == "chatgpt_codex" else 1, row.provider)


__all__ = [
    "background_provider_rank",
    "codex_model_rank",
    "embedding_dimensions",
    "preferred_codex_agent_row",
    "preferred_embedding_row",
]
