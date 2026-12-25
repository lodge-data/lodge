"""Sanitize legacy host context that was persisted as operator text."""

from __future__ import annotations

import re

_WORKSPACE_CONTEXT_RE = re.compile(
    r"\n*\[Workspace context\].*?\[/Workspace context\]\n*",
    re.DOTALL | re.IGNORECASE,
)


def strip_workspace_context(text: str) -> str:
    """Remove host-authored workspace blocks without changing operator text."""

    cleaned = _WORKSPACE_CONTEXT_RE.sub("", text)
    marker = cleaned.lower().find("[workspace context]")
    if marker != -1:
        cleaned = cleaned[:marker]
    return cleaned.strip()


def sanitize_replay_message(message: dict) -> dict:
    """Return replay-safe message content while preserving provider fields."""

    if message.get("role") != "user" or not isinstance(message.get("content"), str):
        return message
    return {**message, "content": strip_workspace_context(message["content"])}

