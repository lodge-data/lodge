"""Shared helpers for managed-pipeline agent-task modules."""

from __future__ import annotations

import uuid
from typing import Any

_ALLOWED_CONTROL_CHARS = {"\t", "\n", "\r"}


def json_safe(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, bytes | bytearray | memoryview):
        return f"<binary {len(value)} bytes>"
    if isinstance(value, str):
        return postgres_json_safe_text(value)
    if isinstance(value, dict):
        return {postgres_json_safe_text(str(key)): json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [json_safe(item) for item in value]
    return value


def postgres_json_safe_text(value: str) -> str:
    return "".join(
        character
        if character in _ALLOWED_CONTROL_CHARS or ord(character) >= 0x20
        else "\ufffd"
        for character in value
    )


__all__ = ["json_safe", "postgres_json_safe_text"]
