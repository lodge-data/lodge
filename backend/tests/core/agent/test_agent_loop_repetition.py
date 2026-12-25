"""A model stream that collapses into repetition is cut and named, not streamed to the cap.

One turn streamed 120 KB of "Let me run it." / "Let me do it." before the
token limit ended it; the operator watched the conversation spin for minutes
and the junk went into history as the turn's answer.
"""

from __future__ import annotations

import pytest

from backend.core.agent.loop.error_messages import REPEATED_OUTPUT_MESSAGE
from backend.core.agent.loop.runner import AgentLoop
from backend.core.agent.loop.text_quality import (
    REPETITION_WINDOW_LINES,
    degenerate_repetition,
)
from backend.tests.core.agent.agent_loop_regression_helpers import FakeClient, _chunk

pytestmark = pytest.mark.unit


def test_a_few_short_lines_repeating_is_degenerate() -> None:
    tics = ["Let me run it.", "Let me do it.", "Let me query graph_edges.", "Let me execute."]
    text = "The catalog query works.\n\n" + "\n\n".join(tics[i % 4] for i in range(30))
    assert degenerate_repetition(text) is True


def test_ordinary_prose_and_lists_are_not_degenerate() -> None:
    prose = "\n".join(
        f"Step {i}: verify the {i}th resource and record its state." for i in range(40)
    )
    assert degenerate_repetition(prose) is False
    # A window that is not yet full is never judged.
    assert degenerate_repetition("Let me run it.\n" * (REPETITION_WINDOW_LINES - 1)) is False
    # Long repeated lines are content (a table, a code block), not a tic.
    long_line = "| " + "x" * 150 + " |"
    assert degenerate_repetition("\n".join([long_line] * 40)) is False


@pytest.mark.asyncio
async def test_runner_cuts_a_collapsed_stream_and_names_the_failure() -> None:
    chunks = [_chunk(text="The catalog query works.\n")] + [
        _chunk(text=line) for line in ["Let me run it.\n", "Let me do it.\n"] * 200
    ]
    fake_client = FakeClient([chunks])
    loop = AgentLoop(
        api_key="test-key", model="test-model", tools=[], system_prompt="Agent test prompt"
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "go"}])]

    errors = [event for event in events if event.type == "error"]
    assert [event.data["message"] for event in errors] == [REPEATED_OUTPUT_MESSAGE]
    assert errors[0].data["terminal_goal_status"] == "blocked"
    # The stream was abandoned well before the model's token budget: the fake
    # pops chunks as they are read, so what is left is what was never read.
    assert len(chunks) > 300
    # The echoes never became the turn's answer.
    assert not any(event.type == "text_final" for event in events)
    assert all(message.get("role") != "assistant" for message in loop.full_messages)
