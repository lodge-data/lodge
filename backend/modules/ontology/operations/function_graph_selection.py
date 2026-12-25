"""Explicit root-relative selection of an already admitted graph snapshot."""

from __future__ import annotations

import math
from typing import Any

from backend.modules.ontology.operations.errors import OperationValidationError


def select_snapshot_entities(
    snapshot: dict[str, Any], matches: dict[str, list[str]] | None
) -> set[str]:
    """Select entities by projected properties; retain only their induced edges.

    Traversal completeness, admission, locks, and size bounds are checked before
    selection. The recorded selector is part of the canonical input contract,
    rather than an implicit row limit. Types without a selector remain included.
    """
    entities = snapshot["entities"]
    if matches is None:
        return {entity["id"] for entity in entities}
    root_id = snapshot["root_entity_id"]
    root = next(entity for entity in entities if entity["id"] == root_id)
    root_properties = root["properties"]
    selected = []
    for entity in entities:
        fields = matches.get(entity["entity_type"], matches.get("*", []))
        # A missing projected field is not evidence of a different value.
        # Reject a misconfigured projection rather than silently omit a row.
        for field in fields:
            if field not in root_properties or field not in entity["properties"]:
                raise OperationValidationError(
                    "function graph selection requires every matching property in both "
                    "the root and entity property projections"
                )
            for value in (root_properties[field], entity["properties"][field]):
                if (value is not None and not isinstance(value, (str, int, float, bool))) or (
                    isinstance(value, float) and not math.isfinite(value)
                ):
                    raise OperationValidationError(
                        "function graph matching properties must be finite scalar values"
                    )
        if entity["id"] == root_id or all(
            _same_value(entity["properties"][field], root_properties[field]) for field in fields
        ):
            selected.append(entity)
    selected_ids = {entity["id"] for entity in selected}
    snapshot["entities"] = selected
    snapshot["relationships"] = [
        relationship
        for relationship in snapshot["relationships"]
        if relationship["from_entity_id"] in selected_ids
        and relationship["to_entity_id"] in selected_ids
    ]
    snapshot["traversal"]["entity_property_matches_root"] = matches
    return selected_ids


def _same_value(left: Any, right: Any) -> bool:
    # JSON booleans are not numbers, even though Python considers True == 1.
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    return bool(left == right)
