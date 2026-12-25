"""Persisted assistant content for cancelled or mid-run-terminated loops.

A page refresh kills the SSE stream and cancels the agent loop before a
final answer exists; the message must fall back to the last narration
segment instead of persisting an empty bubble next to the steps bar.
"""

from __future__ import annotations

import pytest

from backend.api.research.stream import _postprocess_assistant_response

pytestmark = pytest.mark.unit


def test_empty_final_falls_back_to_last_narration() -> None:
    events = [
        {"type": "tool_start", "tool": "run_python"},
        {"type": "text", "text": "I registered the plan and started drafting."},
        {"type": "tool_result", "tool": "run_python", "result": {"ok": True}},
        {"type": "text", "text": "Drafting the matter overview section now."},
    ]

    persisted = _postprocess_assistant_response("", events)

    assert persisted == "Drafting the matter overview section now."


def test_final_text_wins_over_narration() -> None:
    events = [{"type": "text", "text": "intermediate narration"}]

    persisted = _postprocess_assistant_response("Done: delivered the memo.", events)

    assert persisted == "Done: delivered the memo."


def test_no_text_at_all_stays_empty() -> None:
    events = [{"type": "tool_start", "tool": "run_python"}]

    assert _postprocess_assistant_response("", events) == ""
