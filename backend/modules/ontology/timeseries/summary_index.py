"""Compact, policy-filterable aggregates for a complete cohort projection."""

from __future__ import annotations

import json
import uuid
from typing import Any

from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_transitions import (
    order_members,
    transition_members,
)

_DEFAULT_WINDOW = "__default__"


def build_summary_index(
    summaries: dict[uuid.UUID, list[dict[str, Any]]],
    request: HistorySummaryRequest,
) -> dict[str, Any]:
    """Build a bounded owner/window/group index without retaining full values.

    The index is an internal materialization. It retains only the owner ids,
    window membership, group identities, and observation counts needed to
    render a declarative aggregate after the caller's visibility policy is
    applied. Numeric values, timestamps, source refs, and entity documents do
    not enter this projection. A transitions projection additionally retains
    each membership's dimension value, sequence bounds and the values it names
    (``members``, see ``summary_transitions``).
    """

    transitions = request.transitions
    owners: dict[str, dict[str, dict[str, Any]]] = {}
    for owner_id, rows in summaries.items():
        windows: dict[str, dict[str, Any]] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            window = str(row.get("window") or _DEFAULT_WINDOW)
            group = row.get("group")
            if not isinstance(group, dict):
                continue
            group_key = json.dumps(group, sort_keys=True, separators=(",", ":"), allow_nan=False)
            current = windows.setdefault(window, {"groups": set(), "observation_count": 0})
            current["groups"].add(group_key)
            observation_count = row.get("observation_count", 0)
            if isinstance(observation_count, int) and observation_count >= 0:
                current["observation_count"] += observation_count
            if transitions is not None and (member := transition_members(row, transitions)):
                current.setdefault("members", []).append(member)
        if windows:
            owners[str(owner_id)] = {
                window: {
                    "groups": sorted(value["groups"]),
                    "observation_count": value["observation_count"],
                    # Stored in start order, the order a default read renders.
                    **(
                        {"members": order_members(value.get("members", []))}
                        if transitions is not None
                        else {}
                    ),
                }
                for window, value in windows.items()
            }
    return {"owners": owners}


def render_summary_index(
    index: dict[str, Any],
    request: HistorySummaryRequest,
    visible_owner_ids: set[uuid.UUID],
) -> dict[str, Any]:
    """Render only requested measures for the visible part of an index."""

    raw_owners = index.get("owners")
    if not isinstance(raw_owners, dict):
        raise ValueError("Malformed summary projection index.")
    owners = {
        owner_id: value
        for owner_id, value in raw_owners.items()
        if uuid.UUID(str(owner_id)) in visible_owner_ids and isinstance(value, dict)
    }
    requested = set(request.projection.measures if request.projection else ())
    window_keys = [window.key for window in request.windows]
    if not window_keys:
        window_keys = [_DEFAULT_WINDOW]
    windows: list[dict[str, Any]] = []
    for window_key in window_keys:
        groups: set[str] = set()
        entity_count = 0
        observation_count = 0
        for owner in owners.values():
            value = owner.get(window_key)
            if not isinstance(value, dict):
                continue
            entity_count += 1
            groups.update(str(group) for group in value.get("groups", []) if isinstance(group, str))
            observations = value.get("observation_count", 0)
            if isinstance(observations, int) and observations >= 0:
                observation_count += observations
        windows.append(
            {
                "key": window_key,
                "entity_count": entity_count,
                "group_count": len(groups),
                "observation_count": observation_count,
            }
        )

    measures: dict[str, int] = {}
    if "entity_count" in requested:
        measures["entity_count"] = len(owners)
    if "window_entity_count" in requested:
        measures["window_entity_count"] = sum(window["entity_count"] for window in windows)
    if "group_count" in requested:
        measures["group_count"] = sum(window["group_count"] for window in windows)
    if "observation_count" in requested:
        measures["observation_count"] = sum(window["observation_count"] for window in windows)
    if "group_change_count" in requested:
        changes = 0
        for owner in owners.values():
            previous: set[str] | None = None
            for window_key in window_keys:
                value = owner.get(window_key)
                if not isinstance(value, dict):
                    continue
                groups = {str(group) for group in value.get("groups", []) if isinstance(group, str)}
                if previous is not None and groups != previous:
                    changes += 1
                previous = groups
        measures["group_change_count"] = changes

    return {
        "measures": measures,
        "windows": windows,
        "available_windows": [window["key"] for window in windows if window["entity_count"] > 0],
    }


__all__ = ["build_summary_index", "render_summary_index"]
