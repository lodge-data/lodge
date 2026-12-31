"""Sanitize legacy host context that was persisted as operator text."""

from __future__ import annotations

import re

_BLOCK_START = re.compile(r"\[workspace context\]", re.IGNORECASE)
_BLOCK_END = re.compile(r"\[/workspace context\]", re.IGNORECASE)


def strip_workspace_context(text: str) -> str:
    """Remove host-authored workspace blocks without changing operator text."""

    # Scanned forward once. A single pattern for the whole block retries from
    # every newline and every unclosed marker, which is quadratic on long text.
    kept: list[str] = []
    position = 0
    while (start := _BLOCK_START.search(text, position)) and (
        end := _BLOCK_END.search(text, start.end())
    ):
        kept.append(text[position : start.start()].rstrip("\n"))
        position = end.end()
        while text.startswith("\n", position):
            position += 1
    cleaned = "".join([*kept, text[position:]])
    if unclosed := _BLOCK_START.search(cleaned):
        cleaned = cleaned[: unclosed.start()]
    return cleaned.strip()


def sanitize_replay_message(message: dict) -> dict:
    """Return replay-safe message content while preserving provider fields."""

    if message.get("role") != "user" or not isinstance(message.get("content"), str):
        return message
    return {**message, "content": strip_workspace_context(message["content"])}
