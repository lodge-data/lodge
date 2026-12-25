"""Small allowlisted object patching helper."""

from __future__ import annotations

from typing import Any


def apply_patch(obj: Any, data: dict, allowed_fields: set[str]) -> None:
    """Apply allowed keys from *data* to *obj*.

    Keys outside *allowed_fields* are ignored to prevent mass-assignment of
    internal or privileged fields.
    """
    for key, value in data.items():
        if key in allowed_fields:
            setattr(obj, key, value)
