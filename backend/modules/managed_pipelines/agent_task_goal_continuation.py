"""Substantive continuation turns for unattended managed-pipeline goals."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlmodel import Session

from backend.core.agent.goal_state import (
    load_agent_goal_state,
    record_goal_continuation_turn,
    stop_goal_after_turn_error,
)
from backend.core.agent.loop.error_messages import parse_terminal_goal_error
from backend.models.communications.conversations import Conversation, Message
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.agent_task_runtime_loop import _run_agent_loop
from backend.modules.managed_pipelines.agent_task_sink import AgentTaskSink

# A model final response returns control in interactive chat, but it is not a
# terminal condition for an unattended task whose durable goal remains active.
# Cancellation, goal usage limits, per-event inactivity timeout, and this
# far-off guard remain independent brakes.
AGENT_TASK_MAX_CONTINUATIONS = 1000

_CONTINUATION_PROMPT = (
    "Automated continuation: the durable goal is still active. Continue "
    "the substantive work now from the exact persisted state. Do not stop "
    "at a progress report or merely restate the plan while safe in-scope "
    "work remains. Verify the requested deliverable and call update_goal "
    "with status='complete' only when every acceptance condition is actually "
    "satisfied. Follow the goal tool's blocker threshold if a concrete "
    "blocker prevents further progress."
)


def continue_active_goal(
    session: Session,
    session_factory: Callable[[], Session],
    agent: Any,
    initial_result: dict[str, Any],
    project: Project,
    conversation: Conversation,
    sink: AgentTaskSink,
) -> tuple[dict[str, Any], int]:
    """Keep working across model final responses while the goal is active."""

    result = initial_result
    all_events = list(result.get("events") or [])
    continuation_count = 0
    while continuation_count < AGENT_TASK_MAX_CONTINUATIONS:
        terminal_error = next(
            (
                event
                for event in reversed(result.get("events") or [])
                if isinstance(event, dict) and event.get("type") == "error"
            ),
            None,
        )
        if terminal_error is not None:
            goal_status, error_reason = parse_terminal_goal_error(terminal_error)
            stop_goal_after_turn_error(
                session_factory,
                conversation_id=conversation.id,
                status=goal_status,
                reason=error_reason,
            )
            break
        goal_state = load_agent_goal_state(session_factory, conversation.id)
        if not goal_state or str(goal_state.get("status") or "") != "active":
            break
        if sink.is_cancel_requested():
            break
        history = list(getattr(agent, "full_messages", None) or [])
        if not history:
            break
        if history[0].get("role") == "system":
            history = history[1:]
        goal_turn = record_goal_continuation_turn(
            session_factory,
            conversation_id=conversation.id,
        )
        if not goal_turn or str(goal_turn.get("status") or "") != "active":
            break
        continuation_count += 1
        session.add(
            Message(
                tenant_id=project.tenant_id,
                conversation_id=conversation.id,
                role="user",
                content=_CONTINUATION_PROMPT,
                metadata_json={
                    "source": "managed_pipeline_goal_continuation",
                    "continuation": continuation_count,
                },
            )
        )
        sink.record_counts(session, goal_continuation_count=continuation_count)
        session.commit()
        continuation_result = _run_agent_loop(
            agent,
            [*history, {"role": "user", "content": _CONTINUATION_PROMPT}],
            run_id=sink.run_id,
            node_key=sink.node_key,
        )
        all_events.extend(continuation_result.get("events") or [])
        result = {**continuation_result, "events": all_events}
    return result, continuation_count


def run_follow_up_turn(
    session: Session,
    agent: Any,
    result: dict[str, Any],
    project: Project,
    conversation: Conversation,
    sink: AgentTaskSink,
    *,
    prompt_for: Callable[[dict[str, Any]], str | None],
) -> dict[str, Any]:
    """Give a finished run ONE more turn when its caller says the deliverable is missing.

    ``prompt_for`` reads the finished result and returns what to tell the
    agent, or None when nothing is missing. This is context, not a gate: the
    agent gets one turn with an explicit statement of what is missing, and
    whatever it does in that turn is what the caller then judges. A run that
    stopped on a loop error is left alone, because the error (a quota, a
    provider outage) is the thing to report, and another turn would hit it
    again.
    """

    if any(isinstance(e, dict) and e.get("type") == "error" for e in result.get("events") or []):
        return result
    if sink.is_cancel_requested():
        return result
    prompt = prompt_for(result)
    if not prompt:
        return result
    history = list(getattr(agent, "full_messages", None) or [])
    if history and history[0].get("role") == "system":
        history = history[1:]
    if not history:
        return result
    session.add(
        Message(
            tenant_id=project.tenant_id,
            conversation_id=conversation.id,
            role="user",
            content=prompt,
            metadata_json={"source": "agent_task_follow_up"},
        )
    )
    session.commit()
    follow_up = _run_agent_loop(
        agent,
        [*history, {"role": "user", "content": prompt}],
        run_id=sink.run_id,
        node_key=sink.node_key,
    )
    return {
        **follow_up,
        "events": [*(result.get("events") or []), *(follow_up.get("events") or [])],
    }


__all__ = ["AGENT_TASK_MAX_CONTINUATIONS", "continue_active_goal", "run_follow_up_turn"]
