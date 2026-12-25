"""Defensive introspection of OpenAI-style LLM usage objects.

Provider responses (OpenAI, Gemini's OpenAI-compatible endpoint,
MiniMax, etc.) report token usage in slightly different shapes, and a
streaming response may deliver usage as a pydantic object on one chunk
or as a plain dict. This module normalizes any of those into a single
``UsageDetails`` and offers an opt-in observation log so we can see what
a provider actually reports -- including the cached-token split the cost
path does not yet price -- before changing any billing logic.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional

from backend.config import settings

logger = logging.getLogger(__name__)
_ACCOUNTED = object()


def mark_usage_accounted(usage: Any) -> None:
    """Mark an in-process receipt owned by durable per-request settlement.

    The sentinel is deliberately not a boolean a remote provider can forge.
    It never enters the provider request or persisted receipt payload.
    """
    if isinstance(usage, dict):
        usage["_lodge_accounted"] = _ACCOUNTED
    elif usage is not None:
        object.__setattr__(usage, "_lodge_accounted", _ACCOUNTED)


def usage_is_accounted(usage: Any) -> bool:
    return _read(usage, "_lodge_accounted") is _ACCOUNTED


@dataclass(frozen=True)
class UsageDetails:
    """Normalized token usage for a single LLM call."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    # Subset of prompt_tokens the provider served from its context cache.
    # Billed at a steep discount by every provider that exposes it
    # (Gemini 3.5 Flash: $0.15/1M cached vs $1.50/1M fresh). The cost
    # path currently bills the whole prompt at the fresh rate -- see the
    # usage observation log for why that over-reports agent-loop cost.
    cached_tokens: int = 0
    # Subset of completion_tokens spent on hidden reasoning, when the
    # provider breaks it out. Captured for completeness; not yet priced.
    reasoning_tokens: int = 0
    accounted: bool = False

    @property
    def fresh_prompt_tokens(self) -> int:
        """prompt_tokens minus the cache-hit portion (never negative)."""
        return max(self.prompt_tokens - self.cached_tokens, 0)


def _read(obj: Any, key: str) -> Any:
    """Read ``key`` from an object attribute or a mapping entry."""
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def _as_int(value: Any) -> int:
    """Coerce a usage field to int, treating missing/garbage as 0."""
    try:
        return int(value) if value is not None else 0
    except (TypeError, ValueError):
        return 0


def extract_usage_details(usage: Any) -> UsageDetails:
    """Normalize a provider usage object/dict into ``UsageDetails``.

    Tolerates missing fields (returns zeros), pydantic objects, and
    plain dicts. Cached tokens are read from
    ``prompt_tokens_details.cached_tokens`` (the OpenAI-compatible shape)
    with a fallback to the top-level ``cached_content_token_count`` /
    ``cached_tokens`` keys some Gemini transports surface directly.
    """
    if usage is None:
        return UsageDetails()

    prompt_tokens = _as_int(_read(usage, "prompt_tokens"))
    completion_tokens = _as_int(_read(usage, "completion_tokens"))
    total_tokens = _as_int(_read(usage, "total_tokens"))

    prompt_details = _read(usage, "prompt_tokens_details")
    cached_tokens = _as_int(_read(prompt_details, "cached_tokens"))
    if cached_tokens == 0:
        cached_tokens = _as_int(_read(usage, "cached_content_token_count")) or _as_int(
            _read(usage, "cached_tokens")
        )

    completion_details = _read(usage, "completion_tokens_details")
    reasoning_tokens = _as_int(_read(completion_details, "reasoning_tokens"))

    return UsageDetails(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        cached_tokens=cached_tokens,
        reasoning_tokens=reasoning_tokens,
        accounted=usage_is_accounted(usage),
    )


def log_usage_observation(
    *,
    provider: str,
    model: str,
    usage: Any,
    usage_event_count: int,
    conversation_id: Optional[Any] = None,
) -> None:
    """Emit one structured INFO line describing a single LLM call's usage.

    Opt-in via ``settings.llm_usage_debug`` (env
    ``LODGE_LLM_USAGE_DEBUG=true``); silent in production by default. The
    flag is checked before ``usage`` is parsed, so the disabled path is a
    single bool check with no normalization or allocation -- the "zero
    overhead when disabled" contract.

    ``usage_event_count`` is the number of streamed chunks that carried a
    usage object. A value > 1 means the provider emits usage per chunk,
    which a naive ``+=`` accumulator multiplies into an inflated
    prompt-token count. Combined with ``cached_tokens``, this pins down
    whether an over-reported cost is a count problem (per-chunk usage) or
    a rate problem (cache hits billed at the fresh rate).
    """
    if not settings.llm_usage_debug:
        return
    details = extract_usage_details(usage)
    logger.info(
        "llm_usage_observation provider=%s model=%s usage_events=%d "
        "prompt_tokens=%d cached_tokens=%d fresh_prompt_tokens=%d "
        "completion_tokens=%d reasoning_tokens=%d total_tokens=%d conversation_id=%s",
        provider,
        model,
        usage_event_count,
        details.prompt_tokens,
        details.cached_tokens,
        details.fresh_prompt_tokens,
        details.completion_tokens,
        details.reasoning_tokens,
        details.total_tokens,
        conversation_id,
    )
