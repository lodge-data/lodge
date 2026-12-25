"""Asset-border ontology contract compiler and blocked-run recorder."""

from __future__ import annotations

from backend.core.llm.dispatch import has_active_agent
from backend.modules.ontology.asset_contracts.blocked import (
    record_blocked_ontology_projection,
    record_blocked_ontology_projection_for_asset,
)
from backend.modules.ontology.asset_contracts.compile import (
    compile_ontology_contract,
    compile_ontology_contract_for_event,
)
from backend.modules.ontology.asset_contracts.document_scope import is_unconfigured_document
from backend.modules.ontology.asset_contracts.resolution import resolve_entity_resolution_contract
from backend.modules.ontology.asset_contracts.tabular import is_unmapped_datatable
from backend.modules.ontology.asset_contracts.types import (
    CONTRACT_MODE_DISABLED,
    CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS,
    CONTRACT_MODE_ENTITIES_ONLY,
    ENTITY_RESOLUTION_CONTRACT_WILDCARD,
    TABULAR_ENTITY_PROJECTION_MODE_AGENT_ROWS,
    TABULAR_ENTITY_PROJECTION_MODE_METADATA_KEY,
    ContractComponentStatus,
    EffectiveEntityResolutionContract,
    OntologyAssetContract,
    OntologyContractComponent,
    OntologyContractMode,
)

__all__ = [
    "is_unconfigured_document",
    "is_unmapped_datatable",
    "CONTRACT_MODE_DISABLED",
    "CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS",
    "CONTRACT_MODE_ENTITIES_ONLY",
    "ENTITY_RESOLUTION_CONTRACT_WILDCARD",
    "TABULAR_ENTITY_PROJECTION_MODE_AGENT_ROWS",
    "TABULAR_ENTITY_PROJECTION_MODE_METADATA_KEY",
    "ContractComponentStatus",
    "EffectiveEntityResolutionContract",
    "OntologyAssetContract",
    "OntologyContractComponent",
    "OntologyContractMode",
    "compile_ontology_contract",
    "compile_ontology_contract_for_event",
    "has_active_agent",
    "record_blocked_ontology_projection",
    "record_blocked_ontology_projection_for_asset",
    "resolve_entity_resolution_contract",
]
