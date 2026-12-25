"""Source references for agent-facing ontology traversal results."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from backend.core.agent._source_refs import MAX_SOURCE_REFS_PER_RESULT, source_ref


def collect_source_refs(
    *,
    projection: Any,
    nodes: Mapping[uuid.UUID, dict[str, Any]],
    edges: Mapping[uuid.UUID, dict[str, Any]],
) -> tuple[list[dict[str, Any]], bool, int]:
    refs = [projection_source_ref(projection)]
    seen = {(refs[0]["kind"], refs[0]["id"], repr(refs[0]["locator"]))}
    for item in nodes.values():
        _append_item_ref(refs, seen, item=item, fallback_kind="entity")
    for item in edges.values():
        _append_item_ref(refs, seen, item=item, fallback_kind="entity_relationship")
    total = len(refs)
    return (
        refs[:MAX_SOURCE_REFS_PER_RESULT],
        total > MAX_SOURCE_REFS_PER_RESULT,
        total,
    )


def projection_source_ref(projection: Any) -> dict[str, Any]:
    return source_ref(
        kind="network_graph_projection",
        asset_id=projection.id,
        locator=None,
        label="Network graph projection",
    )


def projection_summary(projection: Any) -> dict[str, Any]:
    return {
        "id": str(projection.id),
        "status": "fresh",
        "node_count": projection.node_count,
        "edge_count": projection.edge_count,
        "updated_at": projection.updated_at.isoformat(),
    }


def _append_item_ref(
    refs: list[dict[str, Any]],
    seen: set[tuple[str, str, str]],
    *,
    item: Mapping[str, Any],
    fallback_kind: str,
) -> None:
    kind = item.get("source_asset_kind") or fallback_kind
    asset_id = item.get("source_asset_id") or item["id"]
    if not isinstance(kind, str) or not isinstance(asset_id, (str, uuid.UUID)):
        return
    ref = source_ref(
        kind=kind,
        asset_id=asset_id,
        locator=(
            dict(item["source_locator"])
            if isinstance(item.get("source_locator"), Mapping)
            else None
        ),
        label=item.get("label") or item.get("relationship_type"),
    )
    key = (ref["kind"], ref["id"], repr(ref["locator"]))
    if key not in seen:
        seen.add(key)
        refs.append(ref)


__all__ = ["collect_source_refs", "projection_source_ref", "projection_summary"]
