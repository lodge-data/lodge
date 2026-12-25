"""Shared Pydantic field-validator helpers.

The per-model ``_trim_or_none`` / ``_trim_required`` helpers have been
duplicated across a dozen model files. Consolidating them here keeps
the behavior consistent (whitespace treatment, empty-after-strip
rejection) and reduces drift as new models land.
"""

from __future__ import annotations

from typing import Optional


def trim_required(value: str, label: str) -> str:
    """Trim ``value`` and raise ValueError if the result is empty."""
    trimmed = value.strip()
    if not trimmed:
        raise ValueError(f"{label} must not be empty")
    return trimmed


def trim_or_none(value: Optional[str]) -> Optional[str]:
    """Trim ``value`` and return ``None`` when the result is empty."""
    if value is None:
        return None
    trimmed = value.strip()
    return trimmed or None
