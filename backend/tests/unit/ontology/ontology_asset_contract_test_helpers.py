"""Shared helpers for ontology asset contract unit tests."""

from __future__ import annotations

from backend.modules.ontology.asset_contracts.service import (
    OntologyAssetContract,
    OntologyContractComponent,
)

RELATIONSHIP_COMPONENT_KEY = "deterministic_relationship_projection"


def _relationship_component(contract: OntologyAssetContract) -> OntologyContractComponent:
    return next(
        component
        for component in contract.components
        if component.key == RELATIONSHIP_COMPONENT_KEY
    )
