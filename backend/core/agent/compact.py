"""
Context management for the agent loop.

Tool results are bounded by their tools when they enter history. This module
handles model-window-aware compaction without rewriting persisted history at a
smaller, unrelated fixed limit.
"""

import hashlib
import json
import logging
from copy import deepcopy
from typing import Any

from openai import AsyncOpenAI

from backend.core.agent.loop.vision import (
    IMAGES_KEY,
    VISION_TOKENS_PER_IMAGE,
    estimate_content_tokens,
)
from backend.core.ops.usage_introspection import UsageDetails, extract_usage_details

logger = logging.getLogger(__name__)

MAX_TOOL_RESULTS_TOTAL_CHARS = 50_000

# Layer 3: Auto-compact. Keep the active transcript until the model is near its
# actual context limit. Tool-result and history budgets already bound individual
# payloads; compacting a healthy transcript early discards useful working state
# and invalidates the cached prefix.
COMPACT_THRESHOLD_RATIO = 0.90
DEFAULT_CONTEXT_WINDOW = 128_000


def compact_threshold(context_window: int) -> int:
    """Token count at which history is compacted for this model."""
    return int(context_window * COMPACT_THRESHOLD_RATIO)


# (input_tokens, output_tokens, cached_input_tokens) for the no-op case
# where maybe_compact runs no summary call.
_ZERO_USAGE = UsageDetails()

# Kept byte-readable against openai/codex's
# codex-rs/prompts/templates/compact/prompt.md.
COMPACT_SUMMARY_PROMPT = (
    "You are performing a CONTEXT CHECKPOINT COMPACTION. Create a handoff summary for "
    "another LLM that will resume the task.\n\n"
    "Include:\n"
    "- Current progress and key decisions made\n"
    "- Important context, constraints, or user preferences\n"
    "- What remains to be done (clear next steps)\n"
    "- Any critical data, examples, or references needed to continue\n\n"
    "Be concise, structured, and focused on helping the next LLM seamlessly continue the work."
)

SUMMARY_PREFIX = (
    "Another language model started to solve this problem and produced a summary of its "
    "thinking process. You also have access to the state of the tools that were used by that "
    "language model. Use this to build on the work that has already been done and avoid "
    "duplicating work. Here is the summary produced by the other language model, use the "
    "information in this summary to assist with your own analysis:"
)
COMPACT_USER_MESSAGE_MAX_TOKENS = 20_000


def estimate_tokens(messages: list[dict]) -> int:
    """Rough token estimate: text ~1 token / 4 chars.

    Image content is counted by a flat per-image allowance via
    :func:`estimate_content_tokens` rather than its base64 length, which
    would over-count by ~300x and evict rendered pages before the model
    sees them.
    """
    total = 0
    for m in messages:
        content = m.get("content")
        output = m.get("output")
        apart = {"content", IMAGES_KEY} | ({"output"} if isinstance(output, list) else set())
        meta = {k: v for k, v in m.items() if k not in apart}
        total += len(json.dumps(meta)) // 4
        total += estimate_content_tokens(content)
        total += VISION_TOKENS_PER_IMAGE * len(m.get(IMAGES_KEY) or [])
        if isinstance(output, list):
            total += estimate_content_tokens(output)
    return total


async def maybe_compact(
    messages: list[dict],
    client: AsyncOpenAI,
    model: str,
    context_window: int = DEFAULT_CONTEXT_WINDOW,
    *,
    force: bool = False,
) -> tuple[list[dict], bool, UsageDetails]:
    """Check if messages exceed the context threshold and compact if needed.

    Returns messages, whether compaction ran, and the summary call's usage.
    Accounting ownership travels with the receipt, even if the tenant's
    funding policy changes before the enclosing run completes.
    """
    tokens = estimate_tokens(messages)
    threshold = compact_threshold(context_window)

    if not force and tokens < threshold:
        return messages, False, _ZERO_USAGE

    logger.info(
        "Auto-compact triggered: %d estimated tokens (threshold %d, forced=%s)",
        tokens,
        threshold,
        force,
    )

    if len(messages) < 2:
        return messages, False, _ZERO_USAGE

    system_msg = messages[0] if messages[0].get("role") == "system" else None
    to_compact = messages[1:] if system_msg else messages
    if not to_compact:
        return messages, False, _ZERO_USAGE

    try:
        summary, usage = await _generate_summary(client, model, to_compact)
        compacted: list[dict[str, Any]] = []
        if system_msg:
            compacted.append(system_msg)
        retained_users = _retained_user_messages(to_compact)
        context_compaction: dict[str, Any] = {
            "reason": "context_window",
            "removed_message_count": len(to_compact),
            "kept_recent_message_count": len(retained_users),
            "original_estimated_tokens": tokens,
            "threshold_estimated_tokens": threshold,
            "removed_messages": _removed_message_manifest(
                messages,
                start_index=1 if system_msg else 0,
                count=len(to_compact),
            ),
        }
        summary_msg = {
            "role": "user",
            "content": f"{SUMMARY_PREFIX}\n{summary}",
            "context_compaction": context_compaction,
        }
        compacted.extend(retained_users)
        compacted.append(summary_msg)

        new_tokens = estimate_tokens(compacted)
        context_compaction["compacted_estimated_tokens"] = new_tokens
        logger.info(
            "Auto-compact complete: %d -> %d estimated tokens",
            tokens,
            new_tokens,
        )
        return compacted, True, usage

    except Exception:
        logger.exception("Auto-compact failed, continuing with full context")
        return messages, False, _ZERO_USAGE


def _retained_user_messages(messages: list[dict]) -> list[dict]:
    """Mirror Codex local compaction's newest-user-message retention budget."""

    selected: list[dict] = []
    remaining = COMPACT_USER_MESSAGE_MAX_TOKENS
    for message in reversed(messages):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str) and content.startswith(SUMMARY_PREFIX):
            continue
        tokens = estimate_content_tokens(content)
        if tokens > remaining:
            if remaining <= 0 or not isinstance(content, str):
                break
            selected.append(
                {
                    **deepcopy(message),
                    "content": _truncate_middle_to_token_budget(content, remaining),
                }
            )
            break
        selected.append(deepcopy(message))
        remaining -= tokens
        if remaining <= 0:
            break
    selected.reverse()
    return selected


def _truncate_middle_to_token_budget(content: str, max_tokens: int) -> str:
    """Mirror Codex's UTF-8-safe middle truncation for retained user turns."""

    max_bytes = max(max_tokens, 0) * 4
    encoded = content.encode("utf-8")
    if max_tokens > 0 and len(encoded) <= max_bytes:
        return content
    if max_bytes == 0:
        return f"…{(len(encoded) + 3) // 4} tokens truncated…"

    left_budget = max_bytes // 2
    right_budget = max_bytes - left_budget
    left = encoded[:left_budget].decode("utf-8", errors="ignore")
    right = encoded[-right_budget:].decode("utf-8", errors="ignore")
    kept_bytes = len(left.encode("utf-8")) + len(right.encode("utf-8"))
    removed_tokens = (max(len(encoded) - kept_bytes, 0) + 3) // 4
    return f"{left}…{removed_tokens} tokens truncated…{right}"


async def _generate_summary(
    client: AsyncOpenAI,
    model: str,
    messages_to_summarize: list[dict],
) -> tuple[str, UsageDetails]:
    """Call the LLM to summarize a set of messages.

    Returns (summary_text, (input_tokens, output_tokens, cached_input_tokens)).
    """
    # Format the messages as readable text for the summary prompt
    parts = []
    for msg in messages_to_summarize:
        role = msg.get("role", "unknown").upper()
        content = msg.get("content", "")
        tool_calls = msg.get("tool_calls", [])

        if content:
            text = content if isinstance(content, str) else json.dumps(content)
            parts.append(f"{role}: {text}")
        if tool_calls:
            for tc in tool_calls:
                fn = tc.get("function", {})
                parts.append(
                    f"{role} [tool_call: {fn.get('name', '?')}({fn.get('arguments', '')})]"
                )

    conversation_text = "\n\n".join(parts)

    response = await client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": COMPACT_SUMMARY_PROMPT},
            {"role": "user", "content": conversation_text},
        ],
        max_tokens=2000,
        temperature=0.1,
    )

    text = response.choices[0].message.content or "No summary generated."
    usage = extract_usage_details(response.usage)
    return text, usage


def _removed_message_manifest(
    messages: list[dict],
    *,
    start_index: int,
    count: int,
) -> list[dict[str, Any]]:
    removed = messages[start_index : start_index + count]
    manifest: list[dict[str, Any]] = []
    for offset, message in enumerate(removed):
        content = message.get("content")
        if isinstance(content, str):
            content_bytes = content.encode("utf-8")
            content_chars = len(content)
        else:
            serialized = json.dumps(content, ensure_ascii=False, sort_keys=True)
            content_bytes = serialized.encode("utf-8")
            content_chars = len(serialized)
        manifest.append(
            {
                "index": start_index + offset,
                "role": message.get("role", "unknown"),
                "content_chars": content_chars,
                "content_sha256": hashlib.sha256(content_bytes).hexdigest(),
            }
        )
    return manifest
