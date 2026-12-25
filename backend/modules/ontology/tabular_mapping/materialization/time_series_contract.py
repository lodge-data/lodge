"""Definition identity and value equivalence for persisted timeline caches."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def property_signature(
    properties: list[dict[str, Any]],
) -> tuple[tuple[str, str, str, str, str], ...]:
    signature = [
        (
            str(prop["property"]),
            str(prop["timestamp_column"]),
            str(prop["value_column"]),
            str(prop["value_type"]),
            str(prop.get("shadow") or "latest"),
        )
        for prop in properties
    ]
    return tuple(sorted(signature, key=lambda item: item[0]))


def definition_fingerprint(properties: list[dict[str, Any]]) -> str:
    payload = json.dumps(property_signature(properties), separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def equivalent_value_definitions(
    previous: list[dict[str, Any]],
    current: list[dict[str, Any]],
    *,
    previous_fingerprint: str,
    current_fingerprint: str,
) -> bool:
    """Validate retained definitions before considering cache reuse.

    Shadow aggregation changes the entity's scalar summary, not its timeline.
    This proves only definition equivalence. The caller must separately prove
    the source transaction, identity, scope, and cache publication provenance.
    Duplicate property names are ambiguous and cannot support this proof.
    """
    if not previous or not current:
        return False
    try:
        before = property_signature(previous)
        after = property_signature(current)
    except (KeyError, TypeError):
        return False
    if any(len({row[0] for row in rows}) != len(rows) for rows in (before, after)):
        return False
    return (
        definition_fingerprint(previous) == previous_fingerprint
        and definition_fingerprint(current) == current_fingerprint
        and tuple(row[:4] for row in before) == tuple(row[:4] for row in after)
    )
