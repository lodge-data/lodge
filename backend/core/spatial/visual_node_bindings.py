"""Validated one-to-one bindings from immutable GLB nodes to ontology parts."""

from __future__ import annotations

import uuid
from typing import Any

MAX_VISUAL_NODE_BINDINGS = 512
MAX_VISUAL_NODE_PATH_DEPTH = 32


def parse_visual_node_bindings(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_VISUAL_NODE_BINDINGS:
        raise ValueError(
            f"visual_node_bindings must be an array with at most {MAX_VISUAL_NODE_BINDINGS} items"
        )
    normalized: list[dict[str, Any]] = []
    seen_paths: set[tuple[str, ...]] = set()
    seen_entities: set[uuid.UUID] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, dict) or set(item) != {"entity_id", "node_path"}:
            raise ValueError(
                f"visual_node_bindings[{index}] must contain entity_id and node_path"
            )
        try:
            entity_id = uuid.UUID(str(item["entity_id"]))
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"visual_node_bindings[{index}].entity_id must be a UUID"
            ) from exc
        raw_path = item["node_path"]
        if (
            not isinstance(raw_path, list)
            or not 1 <= len(raw_path) <= MAX_VISUAL_NODE_PATH_DEPTH
            or any(not isinstance(part, str) or not part for part in raw_path)
        ):
            raise ValueError(
                f"visual_node_bindings[{index}].node_path must contain 1 to "
                f"{MAX_VISUAL_NODE_PATH_DEPTH} non-empty names"
            )
        path = tuple(raw_path)
        if path in seen_paths:
            raise ValueError("visual_node_bindings may bind each node path only once")
        if entity_id in seen_entities:
            raise ValueError("visual_node_bindings may bind each entity only once")
        seen_paths.add(path)
        seen_entities.add(entity_id)
        normalized.append({"entity_id": entity_id, "node_path": list(path)})
    return sorted(normalized, key=lambda item: (item["node_path"], str(item["entity_id"])))


def persisted_visual_node_bindings(
    bindings: list[dict[str, Any]],
    *,
    available_paths: list[list[str]],
) -> list[dict[str, Any]]:
    available = {tuple(path) for path in available_paths}
    missing = [item["node_path"] for item in bindings if tuple(item["node_path"]) not in available]
    if missing:
        raise ValueError(
            "visual_node_bindings reference unavailable GLB node paths: "
            + ", ".join("/".join(path) for path in missing[:8])
        )
    return [
        {"entity_id": str(item["entity_id"]), "node_path": list(item["node_path"])}
        for item in bindings
    ]


def visual_node_binding_entity_ids(bindings: list[dict[str, Any]]) -> set[uuid.UUID]:
    return {uuid.UUID(str(item["entity_id"])) for item in bindings}


__all__ = [
    "MAX_VISUAL_NODE_BINDINGS",
    "parse_visual_node_bindings",
    "persisted_visual_node_bindings",
    "visual_node_binding_entity_ids",
]
