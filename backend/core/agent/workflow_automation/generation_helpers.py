"""Low-level, dependency-free helpers shared across the generation submodules."""

from __future__ import annotations

from typing import Any


def _dict_if_present(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _safe_generated_node_key(raw: Any, fallback: str) -> str:
    value = str(raw or fallback).strip()
    safe = "".join(char if char.isalnum() or char in "_.-" else "-" for char in value)
    if not safe or not safe[0].isalpha():
        safe = f"node-{safe or fallback}"
    return safe[:128]
