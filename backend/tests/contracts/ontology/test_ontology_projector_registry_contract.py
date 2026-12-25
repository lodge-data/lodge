"""Unit coverage for the ontology projector registry."""

from __future__ import annotations

import uuid

import pytest

from backend.modules.assets import AssetKind
from backend.modules.ontology.document_projectors.entity import (
    DOCUMENT_ENTITY_PROJECTOR_KEY,
    DOCUMENT_ENTITY_PROJECTOR_STAGE,
)
from backend.modules.ontology.inferred_relationships.projectors import (
    INFERRED_RELATIONSHIP_PROJECTOR_KEY,
    INFERRED_RELATIONSHIP_PROJECTOR_STAGE,
)
from backend.modules.ontology.projection_registry import (
    all_ontology_projectors,
    get_ontology_projector,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    ATTRIBUTE_HUB_PROJECTOR_KEY,
    DETERMINISTIC_RELATIONSHIP_PROJECTOR_STAGE,
    DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY,
    ROW_EDGE_PROJECTOR_KEY,
    STRUCTURED_EVIDENCE_PROJECTOR_KEY,
    TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
    attribute_hub_projection_plan,
)
from backend.modules.ontology.tabular_mapping.projectors.entity import (
    TABULAR_ENTITY_PROJECTOR_KEY,
    TABULAR_ENTITY_PROJECTOR_STAGE,
)

pytestmark = pytest.mark.unit


def test_tabular_entity_projector_is_registered() -> None:
    projector = get_ontology_projector(TABULAR_ENTITY_PROJECTOR_KEY)

    assert projector.key == TABULAR_ENTITY_PROJECTOR_KEY
    assert projector.stage == TABULAR_ENTITY_PROJECTOR_STAGE
    assert projector.source_asset_kind == AssetKind.DATATABLE
    assert projector.output_asset_kind == AssetKind.ENTITY
    assert projector in all_ontology_projectors()


def test_document_entity_projector_is_registered() -> None:
    projector = get_ontology_projector(DOCUMENT_ENTITY_PROJECTOR_KEY)

    assert projector.key == DOCUMENT_ENTITY_PROJECTOR_KEY
    assert projector.stage == DOCUMENT_ENTITY_PROJECTOR_STAGE
    assert projector.source_asset_kind == AssetKind.DOCUMENT
    assert projector.target_asset_key == "entities"
    assert projector.output_asset_kind == AssetKind.ENTITY
    assert projector in all_ontology_projectors()


@pytest.mark.parametrize(
    ("key", "source_kind"),
    [
        (TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY, AssetKind.DATATABLE),
        (ATTRIBUTE_HUB_PROJECTOR_KEY, AssetKind.DATATABLE),
        (ROW_EDGE_PROJECTOR_KEY, AssetKind.DATATABLE),
        (STRUCTURED_EVIDENCE_PROJECTOR_KEY, AssetKind.DATATABLE),
        (DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY, AssetKind.DOCUMENT),
    ],
)
def test_deterministic_relationship_projectors_are_registered(
    key: str,
    source_kind: AssetKind,
) -> None:
    projector = get_ontology_projector(key)

    assert projector.key == key
    assert projector.stage == DETERMINISTIC_RELATIONSHIP_PROJECTOR_STAGE
    assert projector.source_asset_kind == source_kind
    assert projector.target_asset_key == "ontology_relationships"
    assert projector.output_asset_kind == AssetKind.ENTITY
    assert projector in all_ontology_projectors()


def test_attribute_hub_projection_keys_do_not_create_pairwise_edges() -> None:
    entity_ids = [uuid.UUID(int=i) for i in range(1, 5)]

    plan = attribute_hub_projection_plan(
        source_scope={"mapping_id": "mapping-1"},
        attribute_name="skill",
        normalized_value="fractional_cfo",
        source_entity_ids=entity_ids,
    )

    assert plan.hub_key
    assert len(plan.edge_contribution_keys) == len(entity_ids)
    assert len(set(plan.edge_contribution_keys)) == len(entity_ids)


def test_inferred_relationship_projector_is_registered() -> None:
    projector = get_ontology_projector(INFERRED_RELATIONSHIP_PROJECTOR_KEY)

    assert projector.key == INFERRED_RELATIONSHIP_PROJECTOR_KEY
    assert projector.stage == INFERRED_RELATIONSHIP_PROJECTOR_STAGE
    assert projector.source_asset_kind == AssetKind.ENTITY
    assert projector.target_asset_key == "ontology_relationships"
    assert projector.output_asset_kind == AssetKind.ENTITY
    assert projector in all_ontology_projectors()
