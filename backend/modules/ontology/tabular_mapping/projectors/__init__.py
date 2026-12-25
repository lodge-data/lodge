"""Tabular ontology projector manifests."""

from __future__ import annotations

from backend.modules.ontology.tabular_mapping.projectors.agent_entity import (
    TABULAR_AGENT_ENTITY_PROJECTOR,
    TABULAR_AGENT_ENTITY_PROJECTOR_KEY,
    TABULAR_AGENT_ENTITY_PROJECTOR_STAGE,
    tabular_agent_entity_projector_id,
    tabular_agent_entity_write_scope,
)
from backend.modules.ontology.tabular_mapping.projectors.entity import (
    TABULAR_ENTITY_PROJECTOR,
    TABULAR_ENTITY_PROJECTOR_KEY,
    TABULAR_ENTITY_PROJECTOR_STAGE,
    tabular_entity_projector_id,
    tabular_entity_write_scope,
)

__all__ = [
    "TABULAR_AGENT_ENTITY_PROJECTOR",
    "TABULAR_AGENT_ENTITY_PROJECTOR_KEY",
    "TABULAR_AGENT_ENTITY_PROJECTOR_STAGE",
    "TABULAR_ENTITY_PROJECTOR",
    "TABULAR_ENTITY_PROJECTOR_KEY",
    "TABULAR_ENTITY_PROJECTOR_STAGE",
    "tabular_agent_entity_projector_id",
    "tabular_agent_entity_write_scope",
    "tabular_entity_projector_id",
    "tabular_entity_write_scope",
]
