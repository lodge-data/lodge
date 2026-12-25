"""Audit-safe policy taint metadata helpers."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

MAX_POLICY_TAINT_STRING_CHARS = 512
MAX_POLICY_TAINT_LIST_ITEMS = 20

POLICY_TAINT_ALLOWED_KEYS = frozenset(
    {
        "schema",
        "target_kind",
        "target_id",
        "source_kind",
        "source_id",
        "scope",
        "property",
        "property_name",
        "required_capability",
        # Legacy spellings on taint already written to lineage edges. Kept so those
        # entries still translate on read rather than being stripped to nothing.
        "required_role",
        "min_role",
        "reason",
        "label",
        "policy_id",
        "redacted",
        "source",
    }
)

POLICY_TAINT_SOURCE_ALLOWED_KEYS = POLICY_TAINT_ALLOWED_KEYS - {"redacted", "source"}


def sanitize_policy_taint_entry(raw: Mapping[Any, Any]) -> dict[str, Any]:
    """Drop non-policy metadata from a taint entry.

    Policy taint is surfaced in lineage responses, audit contexts, and
    export manifests, so only policy identifiers, roles, and object or
    property references are allowed through. Raw values, locators,
    evidence snippets, and arbitrary nested structures are discarded.
    """

    return _sanitize_policy_taint_mapping(raw, allowed=POLICY_TAINT_ALLOWED_KEYS)


def sanitize_policy_taint_source(raw: Mapping[Any, Any]) -> dict[str, Any]:
    """Return the safe source subset for a derived-from taint reference."""

    return _sanitize_policy_taint_mapping(raw, allowed=POLICY_TAINT_SOURCE_ALLOWED_KEYS)


def _sanitize_policy_taint_mapping(
    raw: Mapping[Any, Any],
    *,
    allowed: frozenset[str],
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for raw_key, raw_value in raw.items():
        if not isinstance(raw_key, str) or raw_key not in allowed:
            continue
        if raw_key == "source":
            if isinstance(raw_value, Mapping):
                source = sanitize_policy_taint_source(raw_value)
                if source:
                    out[raw_key] = source
            continue
        value = _safe_policy_taint_value(raw_value)
        if value is not _MISSING:
            out[raw_key] = value
    return out


_MISSING = object()


def _safe_policy_taint_value(value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, str):
        return value[:MAX_POLICY_TAINT_STRING_CHARS]
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        items = []
        for item in value[:MAX_POLICY_TAINT_LIST_ITEMS]:
            safe = _safe_policy_taint_value(item)
            if safe is not _MISSING:
                items.append(safe)
        return items
    return _MISSING


__all__ = [
    "POLICY_TAINT_ALLOWED_KEYS",
    "POLICY_TAINT_SOURCE_ALLOWED_KEYS",
    "sanitize_policy_taint_entry",
    "sanitize_policy_taint_source",
]
