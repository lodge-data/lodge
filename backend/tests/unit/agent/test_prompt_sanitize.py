"""Host workspace blocks leave persisted text, in time that follows its length."""

from __future__ import annotations

import time

import pytest

from backend.core.agent.prompt_sanitize import strip_workspace_context

OPEN, CLOSE = "[Workspace context]", "[/Workspace context]"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("plain text", "plain text"),
        (f"{OPEN}\nhost\n{CLOSE}\n\nask", "ask"),
        (f"before\n\n{OPEN} host {CLOSE}\n\nafter", "beforeafter"),
        (f"a {OPEN}one{CLOSE} b {OPEN}two{CLOSE} c", "a  b  c"),
        (f"{OPEN.upper()}host{CLOSE.lower()}ask", "ask"),
        (f"ask\n{OPEN}\nnever closed", "ask"),
        (f"{CLOSE} ask", f"{CLOSE} ask"),
    ],
)
def test_blocks_are_removed_and_operator_text_is_kept(text: str, expected: str) -> None:
    assert strip_workspace_context(text) == expected


@pytest.mark.parametrize("text", ["\n" * 200_000 + "ask", OPEN * 20_000, (OPEN + CLOSE) * 10_000])
def test_repetitive_text_is_scanned_once(text: str) -> None:
    started = time.perf_counter()
    strip_workspace_context(text)
    assert time.perf_counter() - started < 1.0
