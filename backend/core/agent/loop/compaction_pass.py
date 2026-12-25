"""One agent-loop compaction pass."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from openai import AsyncOpenAI

from backend.core.agent.compact import compact_threshold, estimate_tokens, maybe_compact
from backend.core.ops.usage_introspection import UsageDetails


@dataclass(frozen=True)
class IterationCompaction:
    messages: list[dict]
    was_compacted: bool
    usage: UsageDetails
    before_tokens: int
    after_tokens: int


class ContextResetter(Protocol):
    async def reset_context(self) -> None: ...


def announced_compaction_tokens(messages: list[dict], context_window: int) -> int | None:
    tokens = estimate_tokens(messages)
    if tokens >= compact_threshold(context_window) and len(messages) >= 8:
        return tokens
    return None


async def run_iteration_compaction(
    messages: list[dict],
    *,
    client: AsyncOpenAI,
    model: str,
    context_window: int,
    force: bool = False,
) -> IterationCompaction:
    before_tokens = estimate_tokens(messages)
    compacted, was_compacted, usage = await maybe_compact(
        messages,
        client,
        model,
        context_window,
        force=force,
    )
    return IterationCompaction(
        messages=compacted,
        was_compacted=was_compacted,
        usage=usage,
        before_tokens=before_tokens,
        after_tokens=estimate_tokens(compacted),
    )


async def recover_from_native_compaction_failure(
    messages: list[dict],
    *,
    client: AsyncOpenAI,
    model: str,
    context_window: int,
    session: ContextResetter,
) -> IterationCompaction:
    """Force host compaction and clear stale provider state before retry."""

    compaction = await run_iteration_compaction(
        messages,
        client=client,
        model=model,
        context_window=context_window,
        force=True,
    )
    if compaction.was_compacted:
        await session.reset_context()
    return compaction


__all__ = [
    "IterationCompaction",
    "announced_compaction_tokens",
    "recover_from_native_compaction_failure",
    "run_iteration_compaction",
]
