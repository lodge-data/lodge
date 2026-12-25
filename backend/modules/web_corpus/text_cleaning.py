"""Text cleanup helpers for web corpus extraction and materialization."""

from __future__ import annotations

from typing import Any


def strip_nul_text(value: str) -> str:
    return value.replace("\x00", "").replace("\ufffd", "")


def strip_nul_json(value: Any) -> Any:
    if isinstance(value, str):
        return strip_nul_text(value)
    if isinstance(value, list):
        return [strip_nul_json(item) for item in value]
    if isinstance(value, dict):
        return {
            strip_nul_text(key) if isinstance(key, str) else key: strip_nul_json(item)
            for key, item in value.items()
        }
    return value


__all__ = ["strip_nul_json", "strip_nul_text"]
