"""Durable provider-native context snapshots for Responses sessions."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from backend.core.agent.loop.vision import without_output_images

_COMPACTION_ITEM_TYPES = frozenset({"compaction", "compaction_summary"})


def build_checkpoint_state(
    *,
    provider: str,
    model: str,
    canonical_items: list[dict[str, Any]],
    canonical_is_standalone_compaction: bool,
    previous_response_id: str | None,
    request_signature: str | None,
    consumed_items: list[dict[str, Any]],
    active_context_tokens: int | None,
) -> dict[str, Any] | None:
    """Serialize provider context without duplicating raw chat history."""

    has_compaction = any(is_compaction_item(item) for item in canonical_items)
    if not has_compaction and not previous_response_id:
        return None
    return {
        "version": 3,
        "provider": provider,
        "model": model,
        # Before the provider compacts, the response id is sufficient to resume
        # the native chain. The complete transcript remains in full_messages and
        # is rebuilt as the retry context by the successor process.
        "canonical_items": canonical_items if has_compaction else [],
        "canonical_is_standalone_compaction": canonical_is_standalone_compaction,
        "previous_response_id": previous_response_id,
        "request_signature": request_signature,
        "consumed_flat_count": len(consumed_items),
        "consumed_prefix_digest": _items_digest(consumed_items),
        "consumed_normalized_prefix_digest": _normalized_items_digest(consumed_items),
        "active_context_tokens": active_context_tokens,
    }


def restore_checkpoint_state(
    state: dict[str, Any] | None,
    *,
    provider: str,
    model: str,
) -> dict[str, Any] | None:
    """Validate a stored snapshot before it enters a model request."""

    if not isinstance(state, dict):
        return None
    version = state.get("version")
    if version not in {1, 2, 3} or state.get("provider") != provider or state.get("model") != model:
        return None
    canonical_items = state.get("canonical_items")
    consumed_count = state.get("consumed_flat_count")
    prefix_digest = state.get("consumed_prefix_digest")
    normalized_prefix_digest = state.get("consumed_normalized_prefix_digest")
    if (
        not isinstance(canonical_items, list)
        or not all(isinstance(item, dict) for item in canonical_items)
        or not isinstance(consumed_count, int)
        or consumed_count < 0
        or not isinstance(prefix_digest, str)
        or not isinstance(normalized_prefix_digest, str)
    ):
        return None
    previous_response_id = (
        state["previous_response_id"]
        if isinstance(state.get("previous_response_id"), str)
        else None
    )
    has_compaction = any(is_compaction_item(item) for item in canonical_items)
    if (version == 1 and not has_compaction) or (not has_compaction and not previous_response_id):
        return None
    return {
        "canonical_items": [dict(item) for item in canonical_items],
        "canonical_is_standalone_compaction": bool(state.get("canonical_is_standalone_compaction")),
        "previous_response_id": previous_response_id,
        "request_signature": (
            state["request_signature"] if isinstance(state.get("request_signature"), str) else None
        ),
        "consumed_flat_count": consumed_count,
        "consumed_prefix_digest": prefix_digest,
        "consumed_normalized_prefix_digest": normalized_prefix_digest,
        "active_context_tokens": (
            state["active_context_tokens"]
            if isinstance(state.get("active_context_tokens"), int)
            and state["active_context_tokens"] >= 0
            else None
        ),
    }


def restored_delta(
    current: list[dict[str, Any]],
    *,
    consumed_count: int,
    prefix_digest: str,
    normalized_prefix_digest: str,
) -> list[dict[str, Any]] | None:
    """Return unsent items, or ``None`` when full replay is required."""

    if consumed_count > len(current):
        return None
    prefix = current[:consumed_count]
    if _items_digest(prefix) == prefix_digest:
        return current[consumed_count:]
    if _normalized_items_digest(prefix) != normalized_prefix_digest:
        return None
    refreshed_runtime_context = [item for item in prefix if _is_replaceable_runtime_input(item)]
    # Preserve function-call adjacency: a pending function_call_output must
    # immediately follow the response being resumed. Refreshed host context is
    # appended after unsent transcript items.
    return [*current[consumed_count:], *refreshed_runtime_context]


def is_compaction_item(item: dict[str, Any]) -> bool:
    return item.get("type") in _COMPACTION_ITEM_TYPES


def latest_compaction_suffix(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for index in range(len(items) - 1, -1, -1):
        if is_compaction_item(items[index]):
            return items[index:]
    return items


def has_prefix(items: list[dict[str, Any]], prefix: list[dict[str, Any]]) -> bool:
    """Whether ``items`` continues ``prefix``, whatever pictures it has since dropped."""

    return len(items) >= len(prefix) and all(
        without_output_images(item) == without_output_images(earlier)
        for item, earlier in zip(items, prefix, strict=False)
    )


def _items_digest(items: list[dict[str, Any]]) -> str:
    items = [without_output_images(item) for item in items]
    encoded = json.dumps(items, sort_keys=True, separators=(",", ":"), default=str).encode()
    return hashlib.sha256(encoded).hexdigest()


def _normalized_items_digest(items: list[dict[str, Any]]) -> str:
    normalized = [
        {"role": "user", "content": "<replaceable-runtime-context>"}
        if _is_replaceable_runtime_input(item)
        else item
        for item in items
    ]
    return _items_digest(normalized)


def _is_replaceable_runtime_input(item: dict[str, Any]) -> bool:
    if item.get("role") != "user":
        return False
    content = item.get("content")
    if not isinstance(content, list):
        return False
    text = "".join(
        str(part.get("text") or "")
        for part in content
        if isinstance(part, dict) and part.get("type") == "input_text"
    )
    return text.startswith(
        (
            '<lodge_internal_context source="goal">',
            '<lodge_internal_context source="goal_completion_audit">',
        )
    )
