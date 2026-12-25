"""Shared constants and primitive validators for asset locators."""

from __future__ import annotations

import json
import math
import re
import uuid
from collections.abc import Mapping
from typing import Any

MAX_LOCATOR_BYTES = 4096
MAX_LOCATOR_ITEMS = 100
MAX_LOCATOR_STRING_LENGTH = 1024
MAX_LOCATOR_ID_LENGTH = 128

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_STABLE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_CELL_ADDRESS_RE = re.compile(r"^[A-Z]{1,3}[1-9][0-9]{0,6}$")
_CELL_RANGE_RE = re.compile(r"^[A-Z]{1,3}[1-9][0-9]{0,6}:[A-Z]{1,3}[1-9][0-9]{0,6}$")
_SHEET_NAME_RE = re.compile(r"^[A-Za-z0-9 _-]{1,32}$")
_COLUMN_NAME_RE = re.compile(r"^[^\x00-\x1f\x7f]{1,128}$")


class LocatorValidationError(ValueError):
    """Raised when a locator payload is malformed or too large."""


def _assert_json_payload(value: Any, role: str) -> None:
    _normalize_json_value(value, role)
    _assert_json_payload_size(value, role)


def _assert_json_payload_size(value: Any, role: str) -> None:
    """Enforce the encoded-size limit for an already-normalized payload."""

    try:
        encoded = json.dumps(value, separators=(",", ":"), sort_keys=True).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise LocatorValidationError(f"{role} must be JSON serializable") from exc
    if len(encoded) > MAX_LOCATOR_BYTES:
        raise LocatorValidationError(
            f"{role} is {len(encoded)} bytes; maximum is {MAX_LOCATOR_BYTES}"
        )


def _normalize_json_value(value: Any, role: str) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise LocatorValidationError(f"{role} contains a non-finite number")
        return value
    if isinstance(value, str):
        if len(value) > MAX_LOCATOR_STRING_LENGTH:
            raise LocatorValidationError(
                f"{role} contains a string longer than {MAX_LOCATOR_STRING_LENGTH}"
            )
        return value
    if isinstance(value, list):
        if len(value) > MAX_LOCATOR_ITEMS:
            raise LocatorValidationError(
                f"{role} contains a list with {len(value)} entries; maximum is {MAX_LOCATOR_ITEMS}"
            )
        return [_normalize_json_value(v, role) for v in value]
    if isinstance(value, Mapping):
        if len(value) > MAX_LOCATOR_ITEMS:
            raise LocatorValidationError(
                f"{role} contains an object with {len(value)} entries; "
                f"maximum is {MAX_LOCATOR_ITEMS}"
            )
        out = {}
        for key, child in value.items():
            if not isinstance(key, str) or not key:
                raise LocatorValidationError(f"{role} object keys must be non-empty strings")
            if len(key) > MAX_LOCATOR_ID_LENGTH:
                raise LocatorValidationError(
                    f"{role} object key {key!r} is longer than {MAX_LOCATOR_ID_LENGTH}"
                )
            out[key] = _normalize_json_value(child, role)
        return out
    raise LocatorValidationError(f"{role} contains unsupported value {type(value).__name__}")


def _reject_unknown(raw: dict[str, Any], allowed: set[str], role: str) -> None:
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise LocatorValidationError(f"{role} has unsupported field(s): {', '.join(unknown)}")


def _require_int(value: Any, role: str, *, min_value: int = 0) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < min_value:
        raise LocatorValidationError(f"{role} must be an integer >= {min_value}")
    return value


def _copy_int(
    raw: dict[str, Any],
    out: dict[str, Any],
    key: str,
    role: str,
    *,
    min_value: int = 0,
) -> None:
    if key in raw:
        out[key] = _require_int(raw[key], f"{role}.{key}", min_value=min_value)


def _copy_span(raw: dict[str, Any], out: dict[str, Any], role: str) -> None:
    has_start = "start_offset" in raw
    has_end = "end_offset" in raw
    if has_start != has_end:
        raise LocatorValidationError(f"{role} must include start_offset and end_offset together")
    if not has_start:
        return
    start = _require_int(raw["start_offset"], f"{role}.start_offset")
    end = _require_int(raw["end_offset"], f"{role}.end_offset")
    if end <= start:
        raise LocatorValidationError(f"{role}.end_offset must be greater than start_offset")
    out["start_offset"] = start
    out["end_offset"] = end


def _copy_uuid(raw: dict[str, Any], out: dict[str, Any], key: str, role: str) -> None:
    if key not in raw:
        return
    out[key] = _require_uuid_string(raw[key], f"{role}.{key}")


def _require_uuid_string(value: Any, role: str) -> str:
    if isinstance(value, uuid.UUID):
        return str(value)
    if not isinstance(value, str) or not _UUID_RE.fullmatch(value):
        raise LocatorValidationError(f"{role} must be a UUID string")
    return str(uuid.UUID(value))


def _copy_stable_string(raw: dict[str, Any], out: dict[str, Any], key: str, role: str) -> None:
    if key not in raw:
        return
    value = raw[key]
    if not isinstance(value, str) or not _STABLE_ID_RE.fullmatch(value):
        raise LocatorValidationError(
            f"{role}.{key} must be letters, digits, underscores, or hyphens"
        )
    out[key] = value


def _copy_text(
    raw: dict[str, Any],
    out: dict[str, Any],
    key: str,
    role: str,
    *,
    max_length: int,
) -> None:
    if key not in raw:
        return
    value = raw[key]
    if not isinstance(value, str) or not value or len(value) > max_length:
        raise LocatorValidationError(f"{role}.{key} must be a non-empty string")
    if any(ord(ch) < 32 and ch not in "\t\n\r" for ch in value):
        raise LocatorValidationError(f"{role}.{key} contains control characters")
    out[key] = value


def _copy_column(raw: dict[str, Any], out: dict[str, Any], key: str, role: str) -> None:
    if key in raw:
        out[key] = _require_column(raw[key], f"{role}.{key}")


def _copy_columns(raw: dict[str, Any], out: dict[str, Any], key: str, role: str) -> None:
    if key not in raw:
        return
    columns = raw[key]
    if not isinstance(columns, list) or len(columns) > MAX_LOCATOR_ITEMS:
        raise LocatorValidationError(
            f"{role}.{key} must be a list with at most {MAX_LOCATOR_ITEMS} entries"
        )
    out[key] = [_require_column(v, f"{role}.{key}[]") for v in columns]


def _require_column(value: Any, role: str) -> str:
    if not isinstance(value, str) or not _COLUMN_NAME_RE.fullmatch(value):
        raise LocatorValidationError(f"{role} is not a valid column name")
    return value


def _copy_property(raw: dict[str, Any], out: dict[str, Any], key: str, role: str) -> None:
    if key in raw:
        out[key] = _require_property(raw[key], f"{role}.{key}")


def _require_property(value: Any, role: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 256:
        raise LocatorValidationError(f"{role} must be a non-empty property name")
    if any(ord(ch) < 32 for ch in value):
        raise LocatorValidationError(f"{role} contains control characters")
    return value


def _require_cell(value: Any, role: str) -> str:
    if not isinstance(value, str) or not _CELL_ADDRESS_RE.fullmatch(value):
        raise LocatorValidationError(f"{role} is not a valid cell address")
    return value


__all__ = [
    "MAX_LOCATOR_BYTES",
    "MAX_LOCATOR_ID_LENGTH",
    "MAX_LOCATOR_ITEMS",
    "MAX_LOCATOR_STRING_LENGTH",
    "LocatorValidationError",
]
