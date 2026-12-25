"""Registered deterministic relationship projector manifests."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from backend.modules.assets import AssetKind
from backend.modules.ontology.projection_registry import (
    OntologyProjectorDefinition,
    register_ontology_projector,
)

DETERMINISTIC_RELATIONSHIP_PROJECTOR_STAGE = "deterministic_relationship_projection"

TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY = "tabular_relationship_join"
ATTRIBUTE_HUB_PROJECTOR_KEY = "attribute_hub_projection"
ROW_EDGE_PROJECTOR_KEY = "row_edge_projection"
STRUCTURED_EVIDENCE_PROJECTOR_KEY = "structured_evidence_projection"
DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY = "document_declared_relationship"
SEMANTIC_FACT_LIFT_PROJECTOR_KEY = "semantic_fact_lift_projection"

TABULAR_RELATIONSHIP_JOIN_PROJECTOR = register_ontology_projector(
    OntologyProjectorDefinition(
        key=TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
        label="Tabular relationship join",
        stage=DETERMINISTIC_RELATIONSHIP_PROJECTOR_STAGE,
        source_asset_kind=AssetKind.DATATABLE,
        target_asset_key="ontology_relationships",
        output_asset_kind=AssetKind.ENTITY,
        description=(
            "Projects approved DataTable relationship mappings into canonical "
            "entity relationships using target mapping identity columns."
        ),
    )
)

ATTRIBUTE_HUB_PROJECTOR = register_ontology_projector(
    OntologyProjectorDefinition(
        key=ATTRIBUTE_HUB_PROJECTOR_KEY,
        label="Attribute hub projection",
        stage=DETERMINISTIC_RELATIONSHIP_PROJECTOR_STAGE,
        source_asset_kind=AssetKind.DATATABLE,
        target_asset_key="ontology_relationships",
        output_asset_kind=AssetKind.ENTITY,
        description=(
            "Projects shared attribute values through canonical hub entities so "
            "same-value traversal does not create pairwise entity cliques."
        ),
    )
)

ROW_EDGE_PROJECTOR = register_ontology_projector(
    OntologyProjectorDefinition(
        key=ROW_EDGE_PROJECTOR_KEY,
        label="Row edge projection",
        stage=DETERMINISTIC_RELATIONSHIP_PROJECTOR_STAGE,
        source_asset_kind=AssetKind.DATATABLE,
        target_asset_key="ontology_relationships",
        output_asset_kind=AssetKind.ENTITY,
        description=(
            "Projects rows that explicitly contain both endpoint identities "
            "into one typed edge per row or grouped row key."
        ),
    )
)

STRUCTURED_EVIDENCE_PROJECTOR = register_ontology_projector(
    OntologyProjectorDefinition(
        key=STRUCTURED_EVIDENCE_PROJECTOR_KEY,
        label="Structured evidence projection",
        stage=DETERMINISTIC_RELATIONSHIP_PROJECTOR_STAGE,
        source_asset_kind=AssetKind.DATATABLE,
        target_asset_key="ontology_relationships",
        output_asset_kind=AssetKind.ENTITY,
        description=(
            "Projects normalized source fields from connectors, transforms, or "
            "workspace materializations into evidence-backed edges."
        ),
    )
)

DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR = register_ontology_projector(
    OntologyProjectorDefinition(
        key=DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY,
        label="Document-declared relationship",
        stage=DETERMINISTIC_RELATIONSHIP_PROJECTOR_STAGE,
        source_asset_kind=AssetKind.DOCUMENT,
        target_asset_key="ontology_relationships",
        output_asset_kind=AssetKind.ENTITY,
        description=(
            "Projects explicit document relationship declarations and spans "
            "after document entity projection has produced canonical endpoints."
        ),
    )
)

SEMANTIC_FACT_LIFT_PROJECTOR = register_ontology_projector(
    OntologyProjectorDefinition(
        key=SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
        label="Semantic fact lift projection",
        stage=DETERMINISTIC_RELATIONSHIP_PROJECTOR_STAGE,
        source_asset_kind=AssetKind.DATATABLE,
        target_asset_key="ontology_relationships",
        output_asset_kind=AssetKind.ENTITY,
        description=(
            "Projects source-defined fact rows with endpoint relationships "
            "into semantic entity-to-entity relationships."
        ),
    )
)


@dataclass(frozen=True)
class AttributeHubProjectionPlan:
    """Stable keys for hub traversal without pairwise entity edges."""

    hub_key: str
    edge_contribution_keys: tuple[str, ...]


def tabular_relationship_projector_id(mapping_id: uuid.UUID | str) -> str:
    """Return the concrete direct-join relationship projector id."""

    return f"{TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY}:{mapping_id}"


def tabular_relationship_write_scope(mapping_id: uuid.UUID | str) -> str:
    """Return the stale-cleanup scope owned by one tabular relationship mapping."""

    return f"{TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY}:{mapping_id}"


def semantic_fact_lift_projector_id(mapping_id: uuid.UUID | str, lift_key: str) -> str:
    """Return the concrete projector id for one source-defined fact-lift contract."""

    return f"{SEMANTIC_FACT_LIFT_PROJECTOR_KEY}:{mapping_id}:{lift_key}"


def semantic_fact_lift_write_scope(mapping_id: uuid.UUID | str, lift_key: str) -> str:
    """Return the stale-cleanup scope owned by one source-defined fact lift."""

    return f"{SEMANTIC_FACT_LIFT_PROJECTOR_KEY}:{mapping_id}:{lift_key}"


def stable_relationship_contribution_key(
    *,
    projector_key: str,
    source_scope: Mapping[str, Any],
    relationship_type: str,
    from_entity_id: uuid.UUID | str,
    to_entity_id: uuid.UUID | str,
) -> str:
    """Return a stable key for one deterministic relationship contribution."""

    payload = {
        "projector_key": projector_key,
        "source_scope": dict(source_scope),
        "relationship_type": relationship_type,
        "from_entity_id": str(from_entity_id),
        "to_entity_id": str(to_entity_id),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def attribute_hub_projection_plan(
    *,
    source_scope: Mapping[str, Any],
    attribute_name: str,
    normalized_value: str,
    source_entity_ids: list[uuid.UUID | str],
) -> AttributeHubProjectionPlan:
    """Return one entity-to-hub contribution key per entity.

    Shared-value projectors must not create pairwise same-value cliques. This
    helper pins the deterministic key shape to ``n`` entity-to-hub edges for
    ``n`` source entities.
    """

    hub_scope = {
        **dict(source_scope),
        "attribute_name": attribute_name,
        "normalized_value": normalized_value,
    }
    hub_key = _fingerprint(
        {
            "projector_key": ATTRIBUTE_HUB_PROJECTOR_KEY,
            "hub_scope": hub_scope,
        }
    )
    edge_keys = tuple(
        stable_relationship_contribution_key(
            projector_key=ATTRIBUTE_HUB_PROJECTOR_KEY,
            source_scope={
                **hub_scope,
                "source_entity_id": str(entity_id),
            },
            relationship_type=f"has_{attribute_name}",
            from_entity_id=entity_id,
            to_entity_id=hub_key,
        )
        for entity_id in sorted({str(entity_id) for entity_id in source_entity_ids})
    )
    return AttributeHubProjectionPlan(hub_key=hub_key, edge_contribution_keys=edge_keys)


def _fingerprint(payload: Mapping[str, Any]) -> str:
    raw = json.dumps(dict(payload), sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


__all__ = [
    "ATTRIBUTE_HUB_PROJECTOR",
    "ATTRIBUTE_HUB_PROJECTOR_KEY",
    "AttributeHubProjectionPlan",
    "DETERMINISTIC_RELATIONSHIP_PROJECTOR_STAGE",
    "DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR",
    "DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY",
    "ROW_EDGE_PROJECTOR",
    "ROW_EDGE_PROJECTOR_KEY",
    "SEMANTIC_FACT_LIFT_PROJECTOR",
    "SEMANTIC_FACT_LIFT_PROJECTOR_KEY",
    "STRUCTURED_EVIDENCE_PROJECTOR",
    "STRUCTURED_EVIDENCE_PROJECTOR_KEY",
    "TABULAR_RELATIONSHIP_JOIN_PROJECTOR",
    "TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY",
    "attribute_hub_projection_plan",
    "semantic_fact_lift_projector_id",
    "semantic_fact_lift_write_scope",
    "stable_relationship_contribution_key",
    "tabular_relationship_projector_id",
    "tabular_relationship_write_scope",
]
