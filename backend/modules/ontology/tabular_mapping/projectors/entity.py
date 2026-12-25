"""Registered tabular entity projector manifest."""

from __future__ import annotations

import uuid

from backend.modules.assets import AssetKind
from backend.modules.ontology.projection_registry import (
    OntologyProjectorDefinition,
    register_ontology_projector,
)

TABULAR_ENTITY_PROJECTOR_KEY = "tabular_entity_projector"
TABULAR_ENTITY_PROJECTOR_STAGE = "entity_projection"

TABULAR_ENTITY_PROJECTOR = register_ontology_projector(
    OntologyProjectorDefinition(
        key=TABULAR_ENTITY_PROJECTOR_KEY,
        label="Tabular entity projector",
        stage=TABULAR_ENTITY_PROJECTOR_STAGE,
        source_asset_kind=AssetKind.DATATABLE,
        target_asset_key="tabular_ontology",
        output_asset_kind=AssetKind.ENTITY,
        description=(
            "Projects approved DataTable ontology mappings into canonical "
            "entities with row-level identity keys and property provenance."
        ),
    )
)


def tabular_entity_projector_id(mapping_id: uuid.UUID | str) -> str:
    """Return the concrete projector id for one mapping."""

    return f"{TABULAR_ENTITY_PROJECTOR_KEY}:{mapping_id}"


def tabular_mapping_id_from_entity_projector(projector_id: str) -> uuid.UUID | None:
    """Return the mapping owned by a concrete tabular entity projector."""

    prefix = f"{TABULAR_ENTITY_PROJECTOR_KEY}:"
    if not projector_id.startswith(prefix):
        return None
    try:
        return uuid.UUID(projector_id.removeprefix(prefix))
    except ValueError:
        return None


def tabular_entity_write_scope(mapping_id: uuid.UUID | str, entity_type: str) -> str:
    """Return the mapping/entity-type scope owned by the projector."""

    return f"{TABULAR_ENTITY_PROJECTOR_KEY}:{mapping_id}:entity_type:{entity_type}"


__all__ = [
    "TABULAR_ENTITY_PROJECTOR",
    "TABULAR_ENTITY_PROJECTOR_KEY",
    "TABULAR_ENTITY_PROJECTOR_STAGE",
    "tabular_entity_projector_id",
    "tabular_mapping_id_from_entity_projector",
    "tabular_entity_write_scope",
]
