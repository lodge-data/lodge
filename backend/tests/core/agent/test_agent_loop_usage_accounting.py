"""Agent-loop token accounting: count each call once, capture cached tokens.

Gemini's OpenAI-compat endpoint emits usage on TWO stream chunks for a
cache hit (an interim chunk without cache details, then a final chunk
carrying cached_tokens). The loop must count a call's usage once, from the
final chunk, and record the cache-hit subset — not sum every usage chunk.
"""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.core.agent.agent_loop_regression_helpers import *  # noqa: F403


def _usage_chunk(prompt: int, completion: int, cached: int | None = None):
    """A streamed chunk carrying only a usage object (no choices)."""
    details = SimpleNamespace(cached_tokens=cached) if cached is not None else None
    usage = SimpleNamespace(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=prompt + completion,
        prompt_tokens_details=details,
        completion_tokens_details=None,
    )
    return SimpleNamespace(usage=usage, choices=[])


@pytest.mark.asyncio
async def test_cache_hit_double_usage_chunk_counts_once():
    """Two usage chunks for one call (Gemini cache-hit shape) -> counted once."""
    stream = [
        _chunk(text="Done."),
        _usage_chunk(7222, 3),  # interim usage chunk, no cache details
        _usage_chunk(7222, 3, cached=4075),  # final usage chunk with cached_tokens
    ]
    loop = AgentLoop(
        api_key="test-key",
        model="gemini-3.5-flash",
        tools=[],
        system_prompt="test",
        provider="google_ai_studio",
    )
    loop._client = FakeClient([stream])  # type: ignore[attr-defined]

    _ = [event async for event in loop.run([{"role": "user", "content": "hi"}])]

    # 7222, not 14444 — the interim chunk must not be summed in.
    assert loop.total_input_tokens == 7222
    assert loop.total_output_tokens == 3
    assert loop.total_cached_input_tokens == 4075


@pytest.mark.asyncio
async def test_cold_call_single_usage_chunk():
    """A cold call emits one usage chunk with no cache details."""
    stream = [
        _chunk(text="Done."),
        _usage_chunk(5000, 12),
    ]
    loop = AgentLoop(
        api_key="test-key",
        model="gemini-3.5-flash",
        tools=[],
        system_prompt="test",
        provider="google_ai_studio",
    )
    loop._client = FakeClient([stream])  # type: ignore[attr-defined]

    _ = [event async for event in loop.run([{"role": "user", "content": "hi"}])]

    assert loop.total_input_tokens == 5000
    assert loop.total_output_tokens == 12
    assert loop.total_cached_input_tokens == 0
