"""Projector registration for inferred relationship projection."""

from __future__ import annotations

from backend.modules.assets import AssetKind
from backend.modules.ontology.inferred_relationships.contracts import (
    INFERRED_RELATIONSHIP_PROJECTOR_KEY,
    INFERRED_RELATIONSHIP_PROJECTOR_STAGE,
)
from backend.modules.ontology.projection_registry import (
    OntologyProjectorDefinition,
    register_ontology_projector,
)

INFERRED_RELATIONSHIP_PROJECTOR = register_ontology_projector(
    OntologyProjectorDefinition(
        key=INFERRED_RELATIONSHIP_PROJECTOR_KEY,
        label="Inferred relationship proposer",
        stage=INFERRED_RELATIONSHIP_PROJECTOR_STAGE,
        source_asset_kind=AssetKind.ENTITY,
        target_asset_key="ontology_relationships",
        output_asset_kind=AssetKind.ENTITY,
        description=(
            "Generates source-scoped model-backed relationship proposals after entity "
            "resolution and profile consolidation have produced stable endpoints."
        ),
    )
)

__all__ = ["INFERRED_RELATIONSHIP_PROJECTOR"]
