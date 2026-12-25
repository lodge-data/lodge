"""Async bridging and event collection for the scheduled agent-task loop."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from backend.core.agent.loop import AgentLoop
from backend.core.agent.run_python.session_executor import WALL_CLOCK_SECONDS
from backend.core.jobs.cancel_flag import is_run_cancel_requested
from backend.modules.managed_pipelines.agent_task_activity import collect_agent_loop_events

# Per-event inactivity window, not a total-runtime cap. collect_agent_loop_events
# wraps each stream read in asyncio.wait_for, so the timer resets on every
# emitted event (text, tool_start, tool_result, ...). A long multi-call document
# assembly — an hour or more of steady tool calls — is therefore never killed by
# this constant; only a single silent stretch can trip it. The longest
# mechanically bounded silent stretch is one run_python execution between its
# tool_start and tool_result events, capped by the sandbox wall clock, so 2x
# that keeps headroom over one execution plus one buffered model turn.
AGENT_TASK_INACTIVITY_TIMEOUT_SECONDS = 2 * WALL_CLOCK_SECONDS


def _loop_failure_event(result: dict[str, Any]) -> dict[str, Any] | None:
    """Return the agent loop's error event when the run hard-failed.

    The loop reports provider/transport failures as an ``error`` event rather
    than raising. When that happens and no answer text was produced, the run
    never did any work, so the real error should fail the node — not the generic
    "did not produce a document" output check downstream.
    """

    if (result.get("final_text") or "").strip():
        return None
    for event in result.get("events") or []:
        if isinstance(event, dict) and event.get("type") == "error":
            message = str(event.get("message") or "").strip()
            if message:
                return event
    return None


def _run_agent_loop(
    agent: AgentLoop,
    messages: list[dict[str, Any]],
    *,
    run_id: uuid.UUID,
    node_key: str,
) -> dict[str, Any]:
    def collect():
        return collect_agent_loop_events(
            agent,
            messages,
            run_id=run_id,
            node_key=node_key,
            inactivity_timeout_seconds=AGENT_TASK_INACTIVITY_TIMEOUT_SECONDS,
            should_cancel=lambda: is_run_cancel_requested(run_id),
        )

    return _run_async(collect())


def _run_async(coro):
    """Run a coroutine from either a sync worker or an already-running loop.

    Both paths preserve the caller's contextvars, notably the ambient test-run
    sandbox scope set by the pipeline executor around node dispatch. The
    durable-loop submission uses ``call_soon_threadsafe`` internally, which
    captures the submitting thread's context when it creates the target task.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # Managed pipeline tasks run in Dramatiq actor threads. Keep every
        # task on that thread's persistent worker loop: the budgeted vector
        # store is cached against this exact loop and may initialize asyncpg
        # state during the agent run.
        from backend.workers.runtime import get_loop

        return get_loop().run_until_complete(coro)

    # A synchronous adapter cannot drive the caller's already-running loop.
    # Use the process-owned durable loop instead of creating a disposable loop:
    # sequential calls then reuse both the same loop and its one accounted
    # vector-pool owner. run_coroutine_threadsafe propagates the submitting
    # thread's context, including the branch/test sandbox scope.
    from backend.workers.runtime import run_durable_coroutine

    return run_durable_coroutine(coro)


__all__ = [
    "AGENT_TASK_INACTIVITY_TIMEOUT_SECONDS",
    "_loop_failure_event",
    "_run_agent_loop",
    "_run_async",
]
