"""Source-reference helpers for claim-level agent citations."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from backend.modules.assets import AssetKind

# Runaway-payload guard only — far above what any real tool result returns
# (read tools emit <= ~10 refs per call). This must NOT act as a working
# eviction layer: the loop's provenance ledger depends on seeing every ref a
# result legitimately carries.
MAX_SOURCE_REFS_PER_RESULT = 256

# Where the loop stamps a result's explanation for carrying no citation, from
# the owning tool's ``Tool.uncitable_reason``. The loop writes it, never a tool
# and never the agent, so its presence always means the tool vouched for the
# result. See ``Tool.uncitable_reason`` for when that is honest.
SOURCE_REFS_UNAVAILABLE_KEY = "source_refs_unavailable"


def ref_key(ref: dict[str, Any]) -> tuple[str, str, str]:
    """Stable identity for a source ref: (kind, id, locator repr).

    The provenance ledger, artifact edge dedupe, and cited-set matching all
    key refs this way — they must stay byte-identical or cited/consulted
    classification silently drifts, so this is the single definition.
    """
    return (str(ref.get("kind")), str(ref.get("id")), repr(ref.get("locator")))


def source_ref(
    *,
    kind: "AssetKind | str",
    asset_id: uuid.UUID | str,
    locator: dict[str, Any] | None = None,
    label: str | None = None,
    edge_type: str = "cites",
) -> dict[str, Any]:
    kind_value = kind if isinstance(kind, str) else kind.value
    return {
        "kind": kind_value,
        "id": str(asset_id),
        "locator": locator or None,
        "label": label,
        "edge_type": edge_type,
    }


def collect_source_refs(value: Any) -> list[dict[str, Any]]:
    """Collect tool-emitted source refs from an arbitrary result payload."""

    refs: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def visit(node: Any) -> None:
        if len(refs) >= MAX_SOURCE_REFS_PER_RESULT:
            return
        if isinstance(node, dict):
            maybe = node.get("source_refs")
            if isinstance(maybe, list):
                for item in maybe:
                    if len(refs) >= MAX_SOURCE_REFS_PER_RESULT:
                        break
                    if not isinstance(item, dict):
                        continue
                    kind = item.get("kind")
                    asset_id = item.get("id")
                    if not isinstance(kind, str) or not isinstance(asset_id, str):
                        continue
                    locator = item.get("locator")
                    key = (kind, asset_id, repr(locator))
                    if key in seen:
                        continue
                    seen.add(key)
                    refs.append(item)
            for child in node.values():
                visit(child)
        elif isinstance(node, list):
            for child in node:
                visit(child)

    visit(value)
    return refs
