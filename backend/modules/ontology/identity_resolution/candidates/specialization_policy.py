"""Schema validation for directional specialization predictions."""

from __future__ import annotations

from collections.abc import Collection

from backend.modules.ontology.identity_resolution.outcomes import (
    SPECIALIZATION_LEFT_TO_RIGHT,
    SPECIALIZATION_RIGHT_TO_LEFT,
)
from backend.modules.ontology.specialization import specialization_endpoint_type_block_reason


def specialization_direction_block_reason(
    outcome: str,
    *,
    left_type: str,
    right_type: str,
    registered_world_types: Collection[str],
) -> str | None:
    """Return why a predicted specialization cannot connect its endpoint types."""

    if outcome == SPECIALIZATION_LEFT_TO_RIGHT:
        source_type, target_type = left_type, right_type
    elif outcome == SPECIALIZATION_RIGHT_TO_LEFT:
        source_type, target_type = right_type, left_type
    else:
        return None
    return specialization_endpoint_type_block_reason(
        source_type=source_type,
        target_type=target_type,
        registered_world_types=registered_world_types,
    )


__all__ = ["specialization_direction_block_reason"]
