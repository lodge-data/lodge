"""Registered document entity projector manifest."""

from __future__ import annotations

import uuid

from backend.modules.assets import AssetKind
from backend.modules.ontology.projection_registry import (
    OntologyProjectorDefinition,
    register_ontology_projector,
)

DOCUMENT_ENTITY_PROJECTOR_KEY = "document_entity_projector"
DOCUMENT_ENTITY_PROJECTOR_STAGE = "entity_projection"

DOCUMENT_ENTITY_PROJECTOR = register_ontology_projector(
    OntologyProjectorDefinition(
        key=DOCUMENT_ENTITY_PROJECTOR_KEY,
        label="Document entity projector",
        stage=DOCUMENT_ENTITY_PROJECTOR_STAGE,
        source_asset_kind=AssetKind.DOCUMENT,
        target_asset_key="entities",
        output_asset_kind=AssetKind.ENTITY,
        description=(
            "Projects document chunk entity mentions into canonical entities "
            "with source contribution rows and chunk-level evidence."
        ),
    )
)


def document_entity_projector_id(document_id: uuid.UUID | str) -> str:
    """Return the concrete projector id for one source document."""

    return f"{DOCUMENT_ENTITY_PROJECTOR_KEY}:{document_id}"


def document_entity_write_scope(document_id: uuid.UUID | str) -> str:
    """Return the document-level write scope owned by the projector."""

    return f"{DOCUMENT_ENTITY_PROJECTOR_KEY}:document:{document_id}"


__all__ = [
    "DOCUMENT_ENTITY_PROJECTOR",
    "DOCUMENT_ENTITY_PROJECTOR_KEY",
    "DOCUMENT_ENTITY_PROJECTOR_STAGE",
    "document_entity_projector_id",
    "document_entity_write_scope",
]
