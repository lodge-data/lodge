"""Property payload builders for semantic fact-lift relationship edges."""

from __future__ import annotations

import uuid
from typing import Any

from backend.modules.ontology.projection_registry.deterministic_relationships import (
    SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
)
from backend.modules.ontology.semantic_fact_lift.contracts import (
    SemanticFactLiftRelationshipSpec,
    SemanticFactLiftSpec,
)


def semantic_fact_lift_edge_properties(
    *,
    mapping_id: uuid.UUID,
    spec: SemanticFactLiftSpec,
    relationship: SemanticFactLiftRelationshipSpec,
) -> dict[str, Any]:
    return {
        **relationship.properties,
        "_semantic_fact_lift": {
            "mapping_id": str(mapping_id),
            "lift_key": spec.key,
            "projector_key": SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
            "relationship_type": relationship.relationship_type,
        },
    }


__all__ = ["semantic_fact_lift_edge_properties"]
