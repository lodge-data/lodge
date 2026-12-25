"""Serialization helpers for entity-resolution contract admin routes."""

from __future__ import annotations

from backend.api.admin_entity.resolution_contracts.contracts import (
    EntityResolutionContractRead,
)
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.identity_resolution import (
    resolution_profile_from_metadata,
    resolution_profile_manifest,
)
from backend.modules.ontology.identity_resolution.contract_policy_columns import (
    without_delegations,
)


def _contract_to_read(row: EntityResolutionContract) -> EntityResolutionContractRead:
    if row.project_id is None:
        raise ValueError("entity resolution contract is not project-scoped")
    resolution_profile = resolution_profile_from_metadata(row.metadata_json, strategy=row.strategy)
    return EntityResolutionContractRead(
        id=row.id,
        tenant_id=row.tenant_id,
        project_id=row.project_id,
        entity_type_name=row.entity_type_name,
        version=row.version,
        enabled=row.enabled,
        strategy=row.strategy,
        resolution_profile=resolution_profile,
        resolution_profile_manifest=resolution_profile_manifest(resolution_profile),
        hard_identifier_namespaces=list(row.hard_identifier_namespaces or []),
        weak_identifier_namespaces=list(row.weak_identifier_namespaces or []),
        identifier_role_config=dict(row.identifier_role_config or {}),
        composite_key_config=dict(row.composite_key_config or {}),
        splink_blocking_config=dict(row.splink_blocking_config or {}),
        splink_comparison_config=dict(row.splink_comparison_config or {}),
        cannot_link_rules=list(row.cannot_link_rules or []),
        survivorship_policy=dict(row.survivorship_policy or {}),
        candidate_storage_policy=dict(row.candidate_storage_policy or {}),
        qa_sample_size=row.qa_sample_size,
        auto_apply_confidence=row.auto_apply_confidence,
        review_mode=row.review_mode,
        activation_gate_config=dict(row.activation_gate_config or {}),
        cluster_validation_policy=dict(row.cluster_validation_policy or {}),
        metadata_json=without_delegations(row.metadata_json),
        created_by=row.created_by,
        updated_by=row.updated_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
