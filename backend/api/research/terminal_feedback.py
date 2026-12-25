"""Guarantee visible terminal feedback for every research-agent turn."""

from __future__ import annotations

from typing import Any

# Re-exported from the loop so the two layers that can report a silent turn
# share one copy owner (see the note in ``error_messages``).
from backend.core.agent.loop.error_messages import (
    EMPTY_RESPONSE_DETAIL,
    EMPTY_RESPONSE_MESSAGE,
)

STOPPED_TEXT = "Stopped by you."

__all__ = [
    "EMPTY_RESPONSE_DETAIL",
    "EMPTY_RESPONSE_MESSAGE",
    "STOPPED_TEXT",
    "ensure_terminal_feedback",
]


def ensure_terminal_feedback(
    final_response: str,
    research_events: list[dict[str, Any]],
    *,
    cancelled: bool,
) -> tuple[str, dict[str, Any]] | None:
    """Append and return feedback when a run has no answer or error.

    The returned event is ready for SSE publication. ``research_events`` is
    updated with the history representation so live and reloaded chat agree.
    """
    if final_response.strip() or any(
        event.get("type") == "error" for event in research_events
    ):
        return None
    if cancelled:
        research_events.append({"type": "text", "text": STOPPED_TEXT})
        return "text_final", {"text": STOPPED_TEXT, "replaces_stream": False}

    payload = {
        "message": EMPTY_RESPONSE_MESSAGE,
        "detail": EMPTY_RESPONSE_DETAIL,
    }
    research_events.append({"type": "error", **payload})
    return "error", payload
