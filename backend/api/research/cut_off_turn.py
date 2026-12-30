"""Give the next turn what a turn had done before its process died.

A finished turn stores its whole model history. A process that is killed only
leaves the steps it had checkpointed for the transcript, so the next turn used
to start from the person's message again and redo the work.
"""

from __future__ import annotations

import json
from typing import Any

_UNFINISHED: dict[str, Any] = {
    "is_error": True,
    "result": {
        "error": (
            "Lodge restarted before this step finished. It may or may not have taken "
            "effect; check before repeating it."
        ),
        "error_kind": "interrupted",
        "retryable": True,
    },
}


def saved_steps(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The checkpointed steps of a cut-off turn as model history.

    Each call is its own message, followed by its result, which
    every provider accepts whatever order the steps finished in.
    """
    from backend.core.agent.loop.messages import build_tool_history_content

    results = {
        event["tool_call_id"]: event
        for event in events
        if event.get("type") == "tool_result" and event.get("tool_call_id")
    }
    messages: list[dict[str, Any]] = []
    seen: set[str] = set()
    for event in events:
        if event.get("type") == "text" and event.get("text"):
            messages.append({"role": "assistant", "content": str(event["text"])})
            continue
        call_id = event.get("tool_call_id")
        if event.get("type") != "tool_start" or not call_id or call_id in seen:
            continue
        seen.add(call_id)
        tool = str(event.get("tool") or "")
        tool_input = event.get("input")
        messages.append(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": tool,
                            "arguments": json.dumps(tool_input or {}, default=str),
                        },
                    }
                ],
            }
        )
        done = results.get(call_id, _UNFINISHED)
        result = done.get("result")
        content, _report = build_tool_history_content(
            result,
            result if isinstance(result, str) else json.dumps(result, default=str),
            is_error=bool(done.get("is_error")),
            llm_override=None,
            tool_name=tool,
            tool_input=tool_input if isinstance(tool_input, dict) else None,
            tool_call_id=call_id,
        )
        messages.append({"role": "tool", "tool_call_id": call_id, "content": content})
    return messages


__all__ = ["saved_steps"]
