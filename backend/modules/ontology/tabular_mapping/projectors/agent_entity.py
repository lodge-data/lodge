"""Registered row-agent tabular entity projector manifest."""

from __future__ import annotations

import uuid

from backend.modules.assets import AssetKind
from backend.modules.ontology.projection_registry import (
    OntologyProjectorDefinition,
    register_ontology_projector,
)

TABULAR_AGENT_ENTITY_PROJECTOR_KEY = "tabular_agent_entity_projector"
TABULAR_AGENT_ENTITY_PROJECTOR_STAGE = "entity_projection"

TABULAR_AGENT_ENTITY_PROJECTOR = register_ontology_projector(
    OntologyProjectorDefinition(
        key=TABULAR_AGENT_ENTITY_PROJECTOR_KEY,
        label="Tabular row-agent entity projector",
        stage=TABULAR_AGENT_ENTITY_PROJECTOR_STAGE,
        source_asset_kind=AssetKind.DATATABLE,
        target_asset_key="tabular_ontology",
        output_asset_kind=AssetKind.ENTITY,
        description=(
            "Treats DataTable rows as source chunks and lets the ontology "
            "agent extract one or more entities from each row with row-level provenance."
        ),
    )
)


def tabular_agent_entity_projector_id(datatable_id: uuid.UUID | str) -> str:
    return f"{TABULAR_AGENT_ENTITY_PROJECTOR_KEY}:{datatable_id}"


def tabular_agent_entity_write_scope(datatable_id: uuid.UUID | str) -> str:
    return f"{TABULAR_AGENT_ENTITY_PROJECTOR_KEY}:{datatable_id}"


__all__ = [
    "TABULAR_AGENT_ENTITY_PROJECTOR",
    "TABULAR_AGENT_ENTITY_PROJECTOR_KEY",
    "TABULAR_AGENT_ENTITY_PROJECTOR_STAGE",
    "tabular_agent_entity_projector_id",
    "tabular_agent_entity_write_scope",
]
