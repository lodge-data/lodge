"""Module-level goal and provider-context helpers for ``AgentLoop.run``."""

from typing import Any

from backend.core.agent.events import AgentEvent
from backend.core.agent.loop.goal_continuation import rejected_completion_message


def _rejected_completion_events(
    verdict: Any,
    *,
    replaces_stream: bool,
) -> tuple[AgentEvent, AgentEvent]:
    """End a rejected attempt so the durable goal resumes in a fresh run."""

    return (
        AgentEvent(
            type="text_final",
            data={
                "text": rejected_completion_message(verdict),
                "replaces_stream": replaces_stream,
            },
        ),
        AgentEvent(type="done", data={}),
    )


def _visual_verification_unavailable_context(provider: str) -> str:
    return (
        "[system] The previous tool rendered page images for the operator UI, "
        "but the active agent transport cannot pass image content to the model "
        f"(provider={provider}). You have NOT visually inspected those images. "
        "Do not claim that you visually checked, inspected, verified, or approved "
        "the render. Treat it as operator-visible evidence only. If the user asked "
        "for visual verification, say that visual verification is unavailable in "
        "this run and ask for operator review or a vision-capable transport before "
        "claiming the render is visually correct."
    )


def _goal_event_from_tool_result(tool_name: str, parsed_result: object) -> dict[str, Any] | None:
    # ``await_background_work`` belongs here for the same reason as the goal
    # tools: it moves the goal out of ``active``, and a controller that does
    # not observe that keeps demanding continuation from a run that has just
    # been parked. ``ask_user`` parks the goal on a decision card the same way.
    if tool_name not in {
        "create_goal",
        "update_goal",
        "get_goal",
        "update_plan",
        "await_background_work",
        "ask_user",
    }:
        return None
    if not isinstance(parsed_result, dict):
        return None
    # ``ask_user`` parks the goal only when it can; an answer that came back
    # in place says nothing about the goal and must not read as "no goal".
    if tool_name == "ask_user" and "goal" not in parsed_result:
        return None
    goal = parsed_result.get("goal")
    if goal is not None and not isinstance(goal, dict):
        return None
    return {"goal": goal}
