import type { AssetTagView } from "@/modules/workspace/api";

export type CoverageStatus =
  | "disabled"
  | "contract_incomplete"
  | "needs_review"
  | "blocked"
  | "missing_mapping"
  | "never_materialized"
  | "running"
  | "failed"
  | "stale"
  | "partial"
  | "up_to_date";

export type ProfileStatus = "missing" | "stale" | "current" | "unknown";

export interface ProjectOption {
  id: string;
  name: string;
}

export interface CompletenessPolicy {
  scope: string;
  tabular_trigger: string;
  document_trigger: string;
  freshness_basis: string;
}

export interface CompletenessSummary {
  total_assets: number;
  mapped_assets: number;
  disabled_assets: number;
  contract_incomplete_assets: number;
  blocked_assets: number;
  needs_review_assets: number;
  missing_mapping_assets: number;
  never_materialized_assets: number;
  running_assets: number;
  failed_assets: number;
  stale_assets: number;
  partial_assets: number;
  up_to_date_assets: number;
}

export interface CompletenessContractPolicy {
  policy_id: string | null;
  inherited: boolean;
  entity_type_scope: "selected" | "unbounded";
  relationship_type_scope: "selected" | "unbounded";
  allowed_entity_types: string[];
  allowed_relationship_types: string[];
  tabular_entity_projection_mode: "mapping" | "agent_rows";
}

export interface CompletenessMapping {
  mapping_id: string;
  name: string;
  version: number;
  status: CoverageStatus;
  reason: string;
  /** The latest run's full error while that failure is the mapping's status. */
  latest_error: string | null;
}

export interface CompletenessAsset {
  asset_id: string;
  asset_kind: string;
  name: string;
  row_count: number;
  updated_at: string | null;
  live_transaction_id: string | null;
  status: CoverageStatus;
  reason: string;
  contract_mode: string;
  contract_status: string;
  contract_reason: string;
  missing_contract_items: string[];
  required_components: string[];
  disabled_components: string[];
  entity_types: string[];
  resolution_modes: Record<string, string>;
  relationship_projectors: string[];
  contract_policy: CompletenessContractPolicy;
  mapping_count: number;
  profile_status: ProfileStatus;
  latest_profile_at: string | null;
  latest_materialized_at: string | null;
  latest_materialization_status: string | null;
  entity_count: number;
  relationship_count: number;
  failed_row_count: number;
  mappings: CompletenessMapping[];
  tags: AssetTagView[];
  /** Full note body; null when the asset has none. */
  note: string | null;
}

export interface CompletenessQueueHealth {
  eligible_documents: number;
  executions: number;
  documents_without_execution: number;
  documents_with_multiple_executions: number;
  invalid_dedupe_key_executions: number;
  queued: number;
  running: number;
  succeeded: number;
  dead_letter: number;
  cancelled: number;
  non_succeeded_executions: number;
  stale_succeeded_executions: number;
  oldest_queued_at: string | null;
  oldest_running_started_at: string | null;
  oldest_dead_lettered_at: string | null;
  oldest_cancelled_at: string | null;
}

export interface CompletenessResponse {
  project_id: string;
  policy: CompletenessPolicy;
  summary: CompletenessSummary;
  assets: CompletenessAsset[];
  document_entity_queue: CompletenessQueueHealth;
}

export type DashboardTab = "assets" | "runs" | "entities" | "config";
export type ContractMode =
  | "disabled"
  | "entities_only"
  | "entities_and_relationships";
export type ResolutionMode =
  | "disabled"
  | "deterministic_only"
  | "probabilistic_auto"
  | "qa_sample";

export interface ContractDraft {
  mode: ContractMode;
  entityProjectionMode: "mapping" | "agent_rows";
  resolutionMode: ResolutionMode;
  // Served-M3 auto-apply gate. Left undefined until the user edits it so the
  // payload can omit it and the backend preserves each contract's current
  // value (see resolutionPayloadForDraft).
  autoApplyConfidence?: number;
  // Where M3's uncertain tail goes: "manual" holds it for a human, "llm"
  // escalates each pair to the LLM judge. Optional so an untouched draft omits
  // it and the backend preserves each contract's current value.
  reviewMode?: "manual" | "llm";
  entityTypeScope?: "selected" | "unbounded";
  relationshipTypeScope?: "selected" | "unbounded";
  allowedEntityTypes: string[];
  allowedRelationshipTypes: string[];
}

export interface DocumentDefaultContract {
  projectionPolicyId: string | null;
  resolutionContractId: string | null;
  mode: ContractMode;
  resolutionMode: ResolutionMode;
  autoApplyConfidence: number;
  reviewMode: "manual" | "llm";
}
