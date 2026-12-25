"""Validation and command schema for operational workspace situations."""

from __future__ import annotations

from typing import Any

TEXT_LIMITS = {
    "title": 512,
    "question": 2_000,
    "summary": 8_000,
    "next_action": 2_000,
}
STATUSES = frozenset({"active", "monitoring", "resolved"})
SEVERITIES = frozenset({"routine", "elevated", "critical"})

SCHEMA: dict[str, Any] = {
    "type": ["object", "null"],
    "description": (
        "Create, replace, or clear the workspace's active operational situation. "
        "Supply null to clear it. The object requires title and accepts question, "
        "summary, next_action, status (active|monitoring|resolved), and severity "
        "(routine|elevated|critical). Workspace-wide and persisted with the same "
        "network workspace snapshot."
    ),
    "properties": {
        "title": {"type": "string", "maxLength": TEXT_LIMITS["title"]},
        "question": {"type": "string", "maxLength": TEXT_LIMITS["question"]},
        "summary": {"type": "string", "maxLength": TEXT_LIMITS["summary"]},
        "next_action": {"type": "string", "maxLength": TEXT_LIMITS["next_action"]},
        "status": {"type": "string", "enum": sorted(STATUSES)},
        "severity": {"type": "string", "enum": sorted(SEVERITIES)},
    },
    "required": ["title"],
}


def normalize(value: Any) -> tuple[dict[str, Any] | None, str | None]:
    """Validate a situation without turning malformed input into deletion."""

    if value is None:
        return None, None
    if not isinstance(value, dict):
        return None, "situation must be an object or null"
    normalized: dict[str, Any] = {}
    for key, limit in TEXT_LIMITS.items():
        raw = value.get(key, "")
        if not isinstance(raw, str):
            return None, f"situation.{key} must be a string"
        text = raw.strip() if key == "title" else raw
        if len(text) > limit:
            return None, f"situation.{key} exceeds {limit} characters"
        normalized[key] = text
    if not normalized["title"]:
        return None, "situation.title is required"
    status = value.get("status", "active")
    severity = value.get("severity", "routine")
    if status not in STATUSES:
        return None, "situation.status must be active, monitoring, or resolved"
    if severity not in SEVERITIES:
        return None, "situation.severity must be routine, elevated, or critical"
    normalized.update(status=status, severity=severity)
    return normalized, None
