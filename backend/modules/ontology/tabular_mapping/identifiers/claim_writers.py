"""Which namespaces a type's records hold claims in, and which mappings write them.

An identifier relationship entry resolves its targets by claims in one
namespace. Save validation, the mapping editor's namespace options and run
dependency tracking all ask the same two questions here, answered from the
claim specs the materializer itself compiles, so a claim inferred from an
identity column or a disabled ``identity_resolution`` counts exactly as it does
when rows are written.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlmodel import Session

from backend.modules.ontology.identity_resolution.contract_admin import active_contract_for_type
from backend.modules.ontology.identity_resolution.types import entity_unique_identifier_namespaces
from backend.modules.ontology.tabular_mapping.identifiers.claims import (
    active_claim_writing_mappings,
    compile_tabular_identifier_claim_specs,
)
from backend.modules.ontology.tabular_mapping.materialization.identifier_targets import (
    entity_unique_claim_specs,
)


def mapping_claim_namespaces(mapping_config: Mapping[str, Any], *, unique_only: bool) -> set[str]:
    """Namespaces a mapping config writes claims in (only ``entity_unique`` ones)."""

    config = dict(mapping_config)
    specs = compile_tabular_identifier_claim_specs(config)
    if unique_only:
        specs = entity_unique_claim_specs(config, specs)
    return {spec.namespace_name for spec in specs}


def unique_namespaces(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
) -> set[str]:
    """Namespaces declared unique for a type: by its contract or an active mapping."""

    contract = active_contract_for_type(
        session, tenant_id=tenant_id, project_id=project_id, entity_type_name=entity_type
    )
    declared = set(entity_unique_identifier_namespaces(contract)) if contract is not None else set()
    for mapping in active_claim_writing_mappings(
        session, tenant_id=tenant_id, project_id=project_id, entity_type_name=entity_type
    ):
        declared |= mapping_claim_namespaces(mapping.mapping_config or {}, unique_only=True)
    return declared


def claim_writer_ids(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    namespace: str,
) -> set[uuid.UUID]:
    """Active mappings of the project that write ``namespace`` claims on ``entity_type`` records.

    A materialization of one of them changes which records an identifier
    entry's values name, so they are that entry's mapping dependencies.
    """

    return {
        mapping.id
        for mapping in active_claim_writing_mappings(
            session, tenant_id=tenant_id, project_id=project_id, entity_type_name=entity_type
        )
        if namespace in mapping_claim_namespaces(mapping.mapping_config or {}, unique_only=False)
    }


__all__ = ["claim_writer_ids", "mapping_claim_namespaces", "unique_namespaces"]
