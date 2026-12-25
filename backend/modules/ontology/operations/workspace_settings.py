from __future__ import annotations

import json
from typing import Any

MAX_WORKSPACE_SETTINGS_JSON_BYTES = 2 * 1024 * 1024


class SettingsJsonTooLargeError(ValueError):
    """The settings blob is structurally valid JSON but over the size cap.

    Typed separately so HTTP callers can map it to 413 without sniffing
    the message text.
    """


def workspace_settings_json_error(
    value: Any,
    *,
    label: str = "settings_json",
) -> str | None:
    if not isinstance(value, dict):
        return f"{label} must be an object"
    try:
        payload = json.dumps(value, separators=(",", ":"), allow_nan=False)
    except (RecursionError, TypeError, ValueError):
        return f"{label} is not valid JSON"
    if len(payload.encode("utf-8")) > MAX_WORKSPACE_SETTINGS_JSON_BYTES:
        return f"{label} exceeds {MAX_WORKSPACE_SETTINGS_JSON_BYTES} bytes"
    return None


def validate_workspace_settings_json(
    value: Any,
    *,
    label: str = "settings_json",
) -> None:
    error = workspace_settings_json_error(value, label=label)
    if error is None:
        return
    if "exceeds" in error and isinstance(value, dict):
        raise SettingsJsonTooLargeError(error)
    raise ValueError(error)
