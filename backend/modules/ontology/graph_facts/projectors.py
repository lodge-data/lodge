"""Projector registration for graph fact proposal decisions."""

from __future__ import annotations

from backend.modules.assets import AssetKind
from backend.modules.ontology.projection_registry import (
    OntologyProjectorDefinition,
    register_ontology_projector,
)

GRAPH_FACT_REVIEW_PROJECTOR_ID = "graph_fact_review"
GRAPH_FACT_MANUAL_PROJECTOR_ID = "manual_graph_fact_assertion"
GRAPH_FACT_REVIEW_PROJECTOR = register_ontology_projector(
    OntologyProjectorDefinition(
        key=GRAPH_FACT_REVIEW_PROJECTOR_ID,
        label="Graph fact review",
        stage="review_decisions",
        source_asset_kind=AssetKind.ENTITY,
        target_asset_key="ontology_graph_facts",
        output_asset_kind=AssetKind.ENTITY,
        description=(
            "Commits accepted ontology fact proposals through the guarded "
            "review-decision projection boundary."
        ),
    )
)
GRAPH_FACT_MANUAL_PROJECTOR = register_ontology_projector(
    OntologyProjectorDefinition(
        key=GRAPH_FACT_MANUAL_PROJECTOR_ID,
        label="Manual graph fact assertion",
        stage="review_decisions",
        source_asset_kind=AssetKind.ENTITY,
        target_asset_key="ontology_graph_facts",
        output_asset_kind=AssetKind.ENTITY,
        description=(
            "Writes operator-authored manual graph facts as protected reviewed projection runs."
        ),
    )
)
GRAPH_FACT_REVIEW_STAGE_ORDER = [
    "entity_projection",
    "entity_resolution",
    "profile_consolidation",
    "deterministic_relationship_projection",
    "inferred_relationship_projection",
    "review_decisions",
    "graph_writes",
    "stale_cleanup",
]
GRAPH_FACT_REVIEW_STAGE_STATUSES = {
    "entity_projection": {"status": "skipped"},
    "entity_resolution": {"status": "skipped"},
    "profile_consolidation": {"status": "skipped"},
    "deterministic_relationship_projection": {"status": "skipped"},
    "inferred_relationship_projection": {"status": "skipped"},
    "review_decisions": {"status": "running"},
    "graph_writes": {"status": "pending"},
    "stale_cleanup": {"status": "skipped"},
}

__all__ = [
    "GRAPH_FACT_MANUAL_PROJECTOR",
    "GRAPH_FACT_MANUAL_PROJECTOR_ID",
    "GRAPH_FACT_REVIEW_PROJECTOR",
    "GRAPH_FACT_REVIEW_PROJECTOR_ID",
    "GRAPH_FACT_REVIEW_STAGE_ORDER",
    "GRAPH_FACT_REVIEW_STAGE_STATUSES",
]
