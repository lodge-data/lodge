"""Stable JSON and fingerprints for project-branch change records."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

DELETED_CHANGE_FINGERPRINT = hashlib.sha256(b"lodge-project-branch-deleted").hexdigest()


def change_fingerprint(value: Any, *, change_type: str) -> str:
    """Fingerprint one ledger change from its recorded details.

    A deletion has no content of its own, but it does have a branch point: the
    Main state it was decided against, kept in ``details["base_fingerprint"]``.
    That has to be part of the fingerprint, or a rebase that re-points the
    deletion at current Main leaves ``after_fingerprint`` equal to the
    committed one -- the change can never be staged again, the commit tree
    keeps the stale branch point, and ``main_has_not_diverged`` fails forever.
    """

    if change_type == "deleted":
        base = value.get("base_fingerprint") if isinstance(value, Mapping) else None
        if not base:
            return DELETED_CHANGE_FINGERPRINT
        return content_fingerprint({"deleted": True, "base_fingerprint": base})
    return content_fingerprint(value)


def content_fingerprint(value: Any) -> str:
    encoded = json.dumps(
        json_safe(value),
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def json_safe(value: Any) -> Any:
    """Return values accepted by PostgreSQL JSONB without losing structure."""

    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        return value if value == value and value not in {float("inf"), float("-inf")} else None
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value) if value.is_finite() else None
    if isinstance(value, Enum):
        return json_safe(value.value)
    if isinstance(value, Mapping):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return [json_safe(item) for item in sorted(value, key=repr)]
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return json_safe(model_dump(mode="json"))
    raise TypeError(f"branch change details contain unsupported {type(value).__name__}")


__all__ = ["DELETED_CHANGE_FINGERPRINT", "change_fingerprint", "content_fingerprint", "json_safe"]
