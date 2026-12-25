"""Bounded ontology diagnostics with explicit complete-value size markers."""

from __future__ import annotations

import json
from typing import Any, Mapping


def _rendered_length(value: Any) -> int:
    return len(json.dumps(value, default=str))


def _bounded(value: Any, *, budget: int) -> Any:
    """Shrink ``value`` to roughly ``budget`` characters, naming what was cut.

    Dicts lose whole entries (listed under ``omitted_keys``), lists lose whole
    tail items (counted under ``omitted_item_count``), and an oversized string
    becomes a labelled preview carrying its true length. Nothing is shortened
    without saying so in the payload itself.
    """

    if _rendered_length(value) <= budget:
        return value
    if isinstance(value, Mapping):
        kept: dict[str, Any] = {}
        omitted: list[str] = []
        remaining = budget
        for key, item in value.items():
            # Room for the key, its quotes, the colon and the separator.
            child_budget = remaining - len(str(key)) - 6
            if child_budget <= 0:
                omitted.append(str(key))
                continue
            child = _bounded(item, budget=child_budget)
            kept[str(key)] = child
            remaining -= _rendered_length(child) + len(str(key)) + 6
        if omitted:
            kept["omitted_keys"] = omitted
        return kept
    if isinstance(value, list):
        kept_items: list[Any] = []
        remaining = budget
        for item in value:
            child = _bounded(item, budget=remaining)
            size = _rendered_length(child) + 1
            if size > remaining:
                break
            kept_items.append(child)
            remaining -= size
        omitted_count = len(value) - len(kept_items)
        if omitted_count:
            return {"items": kept_items, "omitted_item_count": omitted_count}
        return kept_items
    if isinstance(value, str):
        return {"text_preview": value[: max(budget, 0)], "full_length_chars": len(value)}
    return value


_CYCLE_PASSES_KEPT = 20


_PASS_FIELDS: tuple[str, ...] = (
    "pass_number",
    "auto_merges",
    "applied_auto_merges",
    "accepted_merge_reconciliations",
    "review",
    "cannot_link",
    "specialization",
    "fresh_candidates",
    "blind_entities",
    "saturated_entities",
    "candidate_pairs_truncated",
    "sql_blocking_truncated",
    "activation_gate_blocked",
)


def _cycle_summary(cycle: Mapping[str, Any]) -> dict[str, Any]:
    raw_passes = cycle.get("passes")
    raw_passes = raw_passes if isinstance(raw_passes, list) else []
    passes = [item for item in raw_passes if isinstance(item, Mapping)]
    kept = passes[-_CYCLE_PASSES_KEPT:]
    summary: dict[str, Any] = {
        "state": cycle.get("state"),
        "converged": cycle.get("converged"),
        "complete": cycle.get("complete"),
        "unapplied_accepted_merges": cycle.get("unapplied_accepted_merges"),
        "pass_count": len(passes),
        "passes": [
            {field: item[field] for field in _PASS_FIELDS if field in item} for item in kept
        ],
    }
    if len(passes) > len(kept):
        summary["earliest_passes_omitted"] = len(passes) - len(kept)
    return summary
