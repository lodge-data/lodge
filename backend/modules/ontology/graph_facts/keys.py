"""Stable key helpers for ontology graph fact proposals."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from typing import Any

from backend.models.knowledge.ontology_graph_fact_proposals import (
    GRAPH_FACT_KIND_PROFILE_FACT,
    GRAPH_FACT_KIND_RELATIONSHIP,
)


def relationship_proposal_key(
    *,
    from_entity_id: uuid.UUID | str,
    to_entity_id: uuid.UUID | str,
    relationship_type: str,
    relationship_properties: Mapping[str, Any] | None = None,
    valid_from: Any = None,
    valid_to: Any = None,
    distinct_valid_from: bool = False,
) -> str:
    """Return the stable duplicate-suppression key for one relationship fact."""
    return stable_graph_fact_proposal_key(
        {
            "fact_kind": GRAPH_FACT_KIND_RELATIONSHIP,
            "from_entity_id": str(from_entity_id),
            "to_entity_id": str(to_entity_id),
            "relationship_type": str(relationship_type),
            "relationship_properties": dict(relationship_properties or {}),
            "valid_from": valid_from,
            "valid_to": valid_to,
            "distinct_valid_from": distinct_valid_from,
        }
    )


def profile_fact_proposal_key(
    *,
    entity_id: uuid.UUID | str,
    property_name: str,
    proposed_value: Any,
) -> str:
    """Return the stable duplicate-suppression key for one profile fact."""
    return stable_graph_fact_proposal_key(
        {
            "fact_kind": GRAPH_FACT_KIND_PROFILE_FACT,
            "entity_id": str(entity_id),
            "property_name": str(property_name),
            "proposed_value": _json_safe(proposed_value),
        }
    )


def stable_graph_fact_proposal_key(payload: Mapping[str, Any]) -> str:
    """Return a deterministic key for duplicate proposal suppression."""
    raw = json.dumps(_json_safe(dict(payload)), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _json_safe(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, tuple | set | frozenset):
        return [_json_safe(item) for item in value]
    return value


__all__ = [
    "_json_safe",
    "profile_fact_proposal_key",
    "relationship_proposal_key",
    "stable_graph_fact_proposal_key",
]
