"""Shared structured-blocker envelope for agent control tools.

A blocker is a refusal the model must surface to the operator rather
than retry: the envelope is stable so UI renderers and any generic
blocker handling see one shape across workspace kinds.
"""

from __future__ import annotations

from typing import Any


def agent_blocker(
    render_hint: str,
    message: str,
    *,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    blocker: dict[str, Any] = {
        "render_hint": render_hint,
        "blocked": True,
        "message": message,
    }
    if extra:
        blocker.update(extra)
    return blocker


__all__ = ["agent_blocker"]
