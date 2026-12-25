"""Input bounds and validation for ontology traversal."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from backend.core.agent.network_traversal.engine import TraversalRequest

DEFAULT_MAX_HOPS = 3
MAX_HOPS = 6
DEFAULT_MAX_NODES = 250
MAX_NODES = 1_000
DEFAULT_MAX_RESULTS = 25
MAX_RESULTS = 100
MAX_START_IDS = 10
MAX_TARGET_IDS = 100
MAX_FILTER_VALUES = 50

ParsedTraversalRequest = tuple[TraversalRequest, tuple[str, ...], int]


def parse_request(
    tool_input: Mapping[str, Any],
) -> ParsedTraversalRequest | dict[str, Any]:
    starts = _uuid_values(tool_input.get("start_entity_ids"), limit=MAX_START_IDS)
    if isinstance(starts, dict):
        return starts
    if not starts:
        return {"error": "start_entity_ids must contain at least one valid UUID"}
    targets = _uuid_values(tool_input.get("target_entity_ids"), limit=MAX_TARGET_IDS)
    if isinstance(targets, dict):
        return targets
    relationship_types = _string_values(
        tool_input.get("relationship_types"),
        field="relationship_types",
    )
    if isinstance(relationship_types, dict):
        return relationship_types
    target_types = _string_values(
        tool_input.get("target_entity_types"),
        field="target_entity_types",
    )
    if isinstance(target_types, dict):
        return target_types
    direction = tool_input.get("direction", "both")
    if direction not in {"outbound", "inbound", "both"}:
        return {"error": "direction must be outbound, inbound, or both"}
    max_hops = _bounded_int(
        tool_input.get("max_hops"),
        field="max_hops",
        default=DEFAULT_MAX_HOPS,
        minimum=1,
        maximum=MAX_HOPS,
    )
    if isinstance(max_hops, dict):
        return max_hops
    max_nodes = _bounded_int(
        tool_input.get("max_nodes"),
        field="max_nodes",
        default=DEFAULT_MAX_NODES,
        minimum=2,
        maximum=MAX_NODES,
    )
    if isinstance(max_nodes, dict):
        return max_nodes
    if max_nodes < len(starts):
        return {"error": "max_nodes must be at least the number of start_entity_ids"}
    max_results = _bounded_int(
        tool_input.get("max_results"),
        field="max_results",
        default=DEFAULT_MAX_RESULTS,
        minimum=1,
        maximum=MAX_RESULTS,
    )
    if isinstance(max_results, dict):
        return max_results
    return (
        TraversalRequest(
            start_entity_ids=starts,
            target_entity_ids=targets,
            relationship_types=relationship_types,
            direction=direction,
            max_hops=max_hops,
            max_nodes=max_nodes,
        ),
        target_types,
        max_results,
    )


def _uuid_values(value: Any, *, limit: int) -> tuple[uuid.UUID, ...] | dict[str, Any]:
    if value is None:
        return ()
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return {"error": "entity ID fields must be arrays of UUID strings"}
    if len(value) > limit:
        return {"error": f"entity ID field accepts at most {limit} values"}
    parsed: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    for raw in value:
        try:
            entity_id = uuid.UUID(str(raw))
        except (TypeError, ValueError, AttributeError):
            return {"error": f"invalid entity UUID: {raw!r}"}
        if entity_id not in seen:
            parsed.append(entity_id)
            seen.add(entity_id)
    return tuple(parsed)


def _string_values(value: Any, *, field: str) -> tuple[str, ...] | dict[str, Any]:
    if value is None:
        return ()
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return {"error": f"{field} must be an array of strings"}
    if len(value) > MAX_FILTER_VALUES:
        return {"error": f"{field} accepts at most {MAX_FILTER_VALUES} values"}
    parsed: list[str] = []
    seen: set[str] = set()
    for raw in value:
        if not isinstance(raw, str) or not raw.strip():
            return {"error": f"{field} values must be non-empty strings"}
        item = raw.strip()
        if len(item) > 128:
            return {"error": f"{field} values must be at most 128 characters"}
        if item not in seen:
            parsed.append(item)
            seen.add(item)
    return tuple(parsed)


def _bounded_int(
    value: Any,
    *,
    field: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int | dict[str, Any]:
    if value is None:
        return default
    if isinstance(value, bool):
        return {"error": f"{field} must be an integer"}
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return {"error": f"{field} must be an integer"}
    if parsed < minimum or parsed > maximum:
        return {"error": f"{field} must be between {minimum} and {maximum}"}
    return parsed


__all__ = [
    "DEFAULT_MAX_HOPS",
    "DEFAULT_MAX_NODES",
    "DEFAULT_MAX_RESULTS",
    "MAX_FILTER_VALUES",
    "MAX_HOPS",
    "MAX_NODES",
    "MAX_RESULTS",
    "MAX_START_IDS",
    "MAX_TARGET_IDS",
    "parse_request",
]
