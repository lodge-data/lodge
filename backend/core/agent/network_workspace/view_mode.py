"""Normalize view-mode commands against pane lifecycle mutations."""

from __future__ import annotations

from typing import Any

PANE_WRITING_ACTIONS = frozenset({"add_pane", "set_source"})
PANE_DISCARDING_FIELDS = ("reset_all", "close")
PHYSICAL_VIEW_MODES = frozenset({"geographic", "spatial"})


def normalize_view_mode(command: dict[str, Any]) -> str | None:
    """Fold a mode into a newly written pane or return a coherence error."""

    if "view_mode" not in command:
        return None
    for field in PANE_DISCARDING_FIELDS:
        if command.get(field):
            return (
                f"view_mode cannot be combined with {field}: it replaces the "
                "pane the mode would apply to. Send them as two calls."
            )
    if command.get("action") not in PANE_WRITING_ACTIONS:
        return None
    spec = dict(command.get("source_spec") or {})
    spec.setdefault("kind", "ontology")
    view = command.pop("view_mode")
    if view in PHYSICAL_VIEW_MODES and spec.get("kind") != "ontology":
        return (
            "physical views are only available for the ontology graph; "
            f"pane source kind is {spec.get('kind')!r}"
        )
    spec["view"] = view
    command["source_spec"] = spec
    return None


__all__ = ["normalize_view_mode"]
