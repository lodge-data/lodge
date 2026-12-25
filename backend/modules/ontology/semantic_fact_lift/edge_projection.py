"""Projection metadata helpers for semantic fact-lift read-model edges."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from backend.models.knowledge.entities import EntityRelationship
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.relationship_contributions.service import (
    relationship_source_locator,
)


def apply_existing_semantic_edge_projection(
    edge: EntityRelationship,
    *,
    envelope: ProjectionEnvelope,
    source_locator: Mapping[str, Any] | None,
    source_locator_validated: bool = False,
) -> bool:
    values = {
        "projection_run_id": envelope.run_id,
        "source_asset_kind": envelope.source.asset_kind.value,
        "source_asset_id": envelope.source.asset_id,
        "source_materialization_id": envelope.source.materialization_id,
        "source_locator": (
            relationship_source_locator(
                projection_envelope=envelope,
                source_locator=source_locator,
                source_locator_validated=source_locator_validated,
            )
            if source_locator is not None
            else None
        ),
        "projector_id": envelope.projector_id,
        "write_scope": envelope.write_scope,
        "confidence": envelope.confidence,
        "review_status": envelope.review_status,
    }
    changed = False
    for key, value in values.items():
        if getattr(edge, key) != value:
            setattr(edge, key, value)
            changed = True
    return changed


__all__ = ["apply_existing_semantic_edge_projection"]
