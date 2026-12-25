"""Identity resolution ontology package."""

from __future__ import annotations

from importlib import import_module
from typing import Any

__all__ = [
    "DEFAULT_CANDIDATE_STORAGE_POLICY",
    "DEFAULT_CLUSTER_VALIDATION_POLICY",
    "ENTITY_GRAPH_REVISION_ACTIVATED_EVENT",
    "IDENTITY_NAMESPACE_CHANGED_EVENT",
    "IDENTIFIER_ROLE_COMPOSITE_COMPONENT",
    "IDENTIFIER_ROLE_ENTITY_UNIQUE",
    "IDENTIFIER_ROLE_FORBIDDEN_AUTO_MERGE",
    "IDENTIFIER_ROLE_GROUPING_KEY",
    "IDENTIFIER_ROLE_WEAK_SIGNAL",
    "CompositeKeyRepairError",
    "IdentityResolutionError",
    "InvalidIdentityNamespaceError",
    "InvalidResolutionContractError",
    "StaleRevisionEvidenceError",
    "ResolutionRunResult",
    "RESOLUTION_PROFILE_AGENTIC_COMPREHENSIVE",
    "RESOLUTION_PROFILE_HYBRID_SEMANTIC",
    "RESOLUTION_PROFILE_METADATA_KEY",
    "RESOLUTION_PROFILE_STRUCTURED_DETERMINISTIC",
    "RESOLUTION_PROFILE_STRUCTURED_PROBABILISTIC",
    "active_entity_graph_revision_id",
    "activate_entity_graph_revision",
    "apply_source_defined_composite_key_disambiguators",
    "backfill_document_context_identifier_claims_for_project",
    "backfill_document_authority_identifier_claims_for_project",
    "backfill_identifier_claims_for_project",
    "backfill_source_defined_identifier_claims_for_project",
    "collect_identity_resolution_accuracy_audit",
    "compile_tabular_identifier_claim_specs",
    "compile_tabular_source_identity_contract",
    "contract_activation_audit_metrics",
    "create_queued_resolution_run",
    "document_authority_enrichment_needs_for_project",
    "document_context_identifier_claim_diagnostics_for_project",
    "create_entity_graph_revision",
    "execute_queued_resolution_run",
    "default_activation_gate_config_for_strategy",
    "default_resolution_profile_for_strategy",
    "ensure_source_defined_resolution_contract_for_mapping",
    "ensure_source_defined_resolution_contracts_for_project",
    "ensure_baseline_entity_graph_revision",
    "ensure_default_resolution_contracts_for_project",
    "ensure_resolution_contract",
    "entity_unique_composite_key_specs",
    "entity_unique_identifier_namespaces",
    "extract_identifier_claims_from_properties",
    "extract_identifier_claims_from_source_path",
    "export_entity_graph_revision",
    "identifier_roles_for_contract",
    "list_entity_graph_revisions",
    "metadata_with_resolution_profile",
    "normalize_composite_key_config",
    "normalize_identifier_value",
    "normalize_identifier_role_config",
    "normalize_namespace_name",
    "normalize_resolution_profile",
    "pair_key",
    "resolution_profile_from_metadata",
    "resolution_profile_manifest",
    "run_contract_resolution",
    "run_committed_contract_resolution",
    "maintain_committed_identity_resolution_run_tables",
    "record_committed_identity_resolution_run_table_maintenance",
    "seed_identity_namespaces",
    "repair_source_identity_definitions_for_project",
    "refresh_entity_graph_revision_metadata",
    "validate_blocking_config",
    "validate_resolution_contract",
    "weak_signal_identifier_namespaces",
]


def __getattr__(name: str) -> Any:
    if name not in __all__:
        raise AttributeError(name)
    service = import_module("backend.modules.ontology.identity_resolution.service")
    value = getattr(service, name)
    globals()[name] = value
    return value
