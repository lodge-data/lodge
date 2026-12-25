"""Contract-backed identity resolution and entity graph revisions."""

from __future__ import annotations

from backend.modules.ontology.document_authority import (
    backfill_document_authority_identifier_claims_for_project,
    document_authority_enrichment_needs_for_project,
)
from backend.modules.ontology.document_context_identifiers.claims import (
    backfill_document_context_identifier_claims_for_project,
)
from backend.modules.ontology.document_context_identifiers.diagnostics import (
    document_context_identifier_claim_diagnostics_for_project,
)
from backend.modules.ontology.identity_resolution.auditing.accuracy_audit import (
    collect_identity_resolution_accuracy_audit,
)
from backend.modules.ontology.identity_resolution.auditing.accuracy_metrics import (
    contract_activation_audit_metrics,
)
from backend.modules.ontology.identity_resolution.claims.claims import (
    backfill_identifier_claims_for_project,
    extract_identifier_claims_from_properties,
    extract_identifier_claims_from_source_path,
)
from backend.modules.ontology.identity_resolution.contracts import (
    default_activation_gate_config_for_strategy,
    ensure_default_resolution_contracts_for_project,
    ensure_resolution_contract,
    seed_identity_namespaces,
    validate_blocking_config,
    validate_resolution_contract,
)
from backend.modules.ontology.identity_resolution.profiles import (
    RESOLUTION_PROFILE_AGENTIC_COMPREHENSIVE,
    RESOLUTION_PROFILE_HYBRID_SEMANTIC,
    RESOLUTION_PROFILE_METADATA_KEY,
    RESOLUTION_PROFILE_STRUCTURED_DETERMINISTIC,
    RESOLUTION_PROFILE_STRUCTURED_PROBABILISTIC,
    default_resolution_profile_for_strategy,
    metadata_with_resolution_profile,
    normalize_resolution_profile,
    resolution_profile_from_metadata,
    resolution_profile_manifest,
)
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    activate_entity_graph_revision,
    active_entity_graph_revision_id,
    create_entity_graph_revision,
    ensure_baseline_entity_graph_revision,
    export_entity_graph_revision,
    list_entity_graph_revisions,
    refresh_entity_graph_revision_metadata,
)
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_maintenance import (
    maintain_committed_identity_resolution_run_tables,
    record_committed_identity_resolution_run_table_maintenance,
    run_committed_contract_resolution,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    create_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.runs import run_contract_resolution
from backend.modules.ontology.identity_resolution.source_contracts.source_contract_store import (
    ensure_source_defined_resolution_contract_for_mapping,
    ensure_source_defined_resolution_contracts_for_project,
)
from backend.modules.ontology.identity_resolution.source_contracts.source_contracts import (
    compile_tabular_source_identity_contract,
)
from backend.modules.ontology.identity_resolution.types import (
    DEFAULT_CANDIDATE_STORAGE_POLICY,
    DEFAULT_CLUSTER_VALIDATION_POLICY,
    ENTITY_GRAPH_REVISION_ACTIVATED_EVENT,
    IDENTIFIER_ROLE_COMPOSITE_COMPONENT,
    IDENTIFIER_ROLE_ENTITY_UNIQUE,
    IDENTIFIER_ROLE_FORBIDDEN_AUTO_MERGE,
    IDENTIFIER_ROLE_GROUPING_KEY,
    IDENTIFIER_ROLE_WEAK_SIGNAL,
    IDENTITY_NAMESPACE_CHANGED_EVENT,
    IdentityResolutionError,
    InvalidIdentityNamespaceError,
    InvalidResolutionContractError,
    ResolutionRunResult,
    StaleRevisionEvidenceError,
    entity_unique_composite_key_specs,
    entity_unique_identifier_namespaces,
    identifier_roles_for_contract,
    normalize_composite_key_config,
    normalize_identifier_role_config,
    normalize_identifier_value,
    normalize_namespace_name,
    pair_key,
    weak_signal_identifier_namespaces,
)
from backend.modules.ontology.tabular_mapping.identifiers.claims import (
    backfill_source_defined_identifier_claims_for_project,
    compile_tabular_identifier_claim_specs,
)
from backend.modules.ontology.tabular_mapping.sources.composite_key_repair import (
    CompositeKeyRepairError,
    apply_source_defined_composite_key_disambiguators,
)
from backend.modules.ontology.tabular_mapping.sources.identity_repair import (
    repair_source_identity_definitions_for_project,
)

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
