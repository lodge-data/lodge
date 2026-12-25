"""Strict time-addressed locator grammar for video assets."""

from __future__ import annotations

import math
from typing import Any

from backend.modules.asset_locators.validation_common import (
    LocatorValidationError,
    _copy_text,
    _copy_uuid,
    _reject_unknown,
)


def validate_video_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    _reject_unknown(
        raw,
        {"start_seconds", "end_seconds", "annotation_id", "surface"},
        role,
    )
    out: dict[str, Any] = {}
    for key in ("start_seconds", "end_seconds"):
        if key not in raw:
            continue
        value = raw[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise LocatorValidationError(f"{role}.{key} must be a number")
        number = float(value)
        if not math.isfinite(number) or number < 0 or number > 604_800:
            raise LocatorValidationError(f"{role}.{key} is outside the supported range")
        out[key] = number
    _copy_uuid(raw, out, "annotation_id", role)
    _copy_text(raw, out, "surface", role, max_length=32)
    if out.get("surface") not in {None, "player", "timeline", "transcript"}:
        raise LocatorValidationError(f"{role}.surface is not supported")
    if "end_seconds" in out and "start_seconds" not in out:
        raise LocatorValidationError(f"{role}.start_seconds is required with end_seconds")
    if "end_seconds" in out and out["end_seconds"] < out["start_seconds"]:
        raise LocatorValidationError(f"{role}.end_seconds must be >= start_seconds")
    return out
