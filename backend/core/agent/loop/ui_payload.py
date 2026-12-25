"""Bounding for the tool-result payload that reaches the UI transport.

The LLM's copy of a tool result has been bounded at write time for a while
(see ``build_tool_history_content``). The operator's copy was not: the
``tool_result`` event carried the full parsed result, and
``backend/api/research/stream.py`` persists that same event dict into
message metadata, which is re-read on every conversation open. One tool
returning 250K rows therefore streamed 250K rows to the browser, wrote
them into a JSONB column, and asked the client to build 250K DOM nodes.

Well-behaved tools already bound their own collections and publish the
``row_count``/``truncated`` convention (``project_sql_query_tool``,
``sql_exec.execution``, ``spreadsheet.query_tools``). This module applies
the same convention at the single emission point so a tool that forgets
cannot take the conversation down with it.

This produces a preview, never a silent truncation. The rows themselves
stay where they already live -- project data tables, the network
workspace, the asset store -- and the UI's Expand action opens the real
source. Everything bounded here is recorded in ``_ui_bounded`` with its
full count so the client renders "showing 200 of 250,000" instead of
quietly rendering less than the agent saw.
"""

from __future__ import annotations

import json
from typing import Any

# Per-collection preview ceiling. The inline table renders into a
# ``max-h-80`` scroll box and the inline graph into a small SVG, so a few
# hundred items is already past what an operator reads inline; the value
# is chosen to stay well clear of the DOM-node count where the browser
# tab becomes unresponsive.
MAX_PREVIEW_ITEMS = 200

# Total serialized ceiling for one event's ``result``. Wide rows can blow
# the byte budget long before they hit MAX_PREVIEW_ITEMS, and this also
# catches payload shapes this module does not model (deep nesting, giant
# strings, base64 blobs).
MAX_RESULT_BYTES = 256_000

# How deep to walk looking for oversized collections. Tool results are
# shallow structured dicts; beyond this the size backstop takes over.
_MAX_DEPTH = 4

# Keys whose list values are load-bearing structure rather than row data.
# Capping these would change how the client interprets the payload rather
# than just how much of it is shown.
STRUCTURAL_LIST_KEYS = frozenset({"columns", "command", "provenance"})


def serialized_bytes(value: Any) -> int:
    """Serialized size of a tool payload, for any caller bounding one.

    Shared with the LLM-history side (``project_branch_tool``) so both bounds
    measure the payload the same way.
    """

    try:
        return len(json.dumps(value, default=str))
    except (TypeError, ValueError):
        return 0


def _bound_collections(
    value: Any,
    *,
    path: str,
    depth: int,
    bounded: dict[str, dict[str, int]],
) -> Any:
    """Cap oversized lists, recording each cap in ``bounded``."""
    if depth > _MAX_DEPTH:
        return value
    if isinstance(value, dict):
        return {
            key: _bound_collections(
                item,
                path=f"{path}.{key}" if path else str(key),
                depth=depth + 1,
                bounded=bounded,
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        key = path.rsplit(".", 1)[-1]
        if key not in STRUCTURAL_LIST_KEYS and len(value) > MAX_PREVIEW_ITEMS:
            bounded[path] = {"shown": MAX_PREVIEW_ITEMS, "total": len(value)}
            value = value[:MAX_PREVIEW_ITEMS]
        return [
            _bound_collections(
                item,
                path=path,
                depth=depth + 1,
                bounded=bounded,
            )
            for item in value
        ]
    return value


def _drop_largest_until_under_budget(
    result: dict[str, Any],
    bounded: dict[str, dict[str, int]],
) -> dict[str, Any]:
    """Replace the biggest top-level values with markers until the payload
    fits. Runs only when per-collection caps were not enough."""
    out = dict(result)
    by_size = sorted(
        ((key, serialized_bytes(value)) for key, value in out.items()),
        key=lambda pair: pair[1],
        reverse=True,
    )
    for key, size in by_size:
        if serialized_bytes(out) <= MAX_RESULT_BYTES:
            break
        # Never drop the small scalars the client dispatches on; without
        # these it cannot pick a renderer and shows a broken card.
        if key in {"render_hint", "row_count", "truncated", "error", "message"}:
            continue
        out[key] = None
        bounded[key] = {"shown": 0, "total": size}
    return out


def bound_ui_tool_result(result: Any) -> Any:
    """Return the operator-facing projection of a parsed tool result.

    Non-dict results pass through untouched apart from the size backstop:
    they carry no collections to cap and the client renders them as text.
    """
    if not isinstance(result, dict):
        if serialized_bytes(result) > MAX_RESULT_BYTES:
            return {
                "truncated": True,
                "_ui_bounded": {"result": {"shown": 0, "total": serialized_bytes(result)}},
            }
        return result

    bounded: dict[str, dict[str, int]] = {}
    out = _bound_collections(result, path="", depth=0, bounded=bounded)
    if serialized_bytes(out) > MAX_RESULT_BYTES:
        out = _drop_largest_until_under_budget(out, bounded)
    if not bounded:
        return out

    out["truncated"] = True
    out["_ui_bounded"] = _merge_bounds(out.get("_ui_bounded"), bounded)
    return out


def _merge_bounds(
    existing: Any,
    bounded: dict[str, dict[str, int]],
) -> dict[str, dict[str, int]]:
    """Combine a tool's own bounding report with this module's.

    ``shown`` always comes from this module, which caps last and therefore
    knows what actually survives. ``total`` keeps the larger of the two: a
    tool that bounded its own rows saw the full result set and published
    the real total, while this module can only count what the tool already
    handed it. Taking the smaller would understate the data and turn a
    labelled preview back into a silent cut.
    """
    if not isinstance(existing, dict):
        return bounded
    merged = {key: dict(value) for key, value in existing.items() if isinstance(value, dict)}
    for key, value in bounded.items():
        prior = merged.get(key)
        prior_total = prior.get("total", 0) if isinstance(prior, dict) else 0
        merged[key] = {
            "shown": value["shown"],
            "total": max(value["total"], prior_total),
        }
    return merged
