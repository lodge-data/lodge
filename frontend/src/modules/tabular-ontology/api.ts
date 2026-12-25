import { apiFetch } from "@/api/client";

export interface TabularOntologyProfile {
  id: string;
  project_id: string;
  datatable_id: string;
  source_transaction_id: string | null;
  schema_fingerprint: string;
  profile_fingerprint: string;
  row_count: number;
  column_profiles: Array<Record<string, unknown>>;
  candidate_keys: Array<Record<string, unknown>>;
  candidate_relationships: Array<Record<string, unknown>>;
  glossary_matches: Array<Record<string, unknown>>;
  warnings: string[];
  captured_at: string;
}

export interface TabularOntologyProposal {
  id: string;
  project_id: string;
  datatable_id: string;
  profile_id: string;
  status: string;
  title: string;
  proposal: Record<string, unknown>;
  mapping_config: Record<string, unknown>;
  confidence: number;
  warnings: string[];
  created_at: string;
  updated_at: string;
}

export interface TabularOntologyMapping {
  id: string;
  project_id: string;
  datatable_id: string;
  proposal_id: string | null;
  version: number;
  status: string;
  name: string;
  schema_fingerprint: string;
  mapping_config: Record<string, unknown>;
  approved_at: string;
  automatic_refresh_paused_at?: string | null;
  automatic_refresh_paused_by?: string | null;
  created_at: string;
  updated_at: string;
  projector_status?: TabularOntologyProjectorStatus | null;
  latest_purge_run?: TabularOntologyMappingPurgeRun | null;
}

export interface TabularOntologyRun {
  id: string;
  project_id: string;
  datatable_id: string;
  mapping_id: string;
  source_transaction_id: string | null;
  schema_fingerprint: string;
  status: string;
  started_at: string;
  first_claimed_at?: string | null;
  completed_at: string | null;
  /** Counts are what the run committed; null (with the reason) when a failed
   *  run's committed counts could not be established. */
  row_count: number | null;
  entity_count: number | null;
  relationship_count: number | null;
  failed_row_count: number | null;
  counts_unavailable_reason?: string | null;
  failures: Array<Record<string, unknown>>;
  /** Async execution: queued -> running -> completed / completed_with_errors
   *  / failed. Progress fields are written by the worker while it runs. */
  stage: string | null;
  active_stage_started_at?: string | null;
  active_stage_heartbeat_at?: string | null;
  phase_progress?: {
    stage?: string;
    completed?: number | null;
    total?: number | null;
    observed_at?: string;
    attempt_steps_seconds?: Record<string, number>;
  };
  rows_processed: number;
  rows_total: number;
  error: string | null;
  lease_expires_at: string | null;
  cancel_requested_at: string | null;
  execution_options: Record<string, unknown>;
  health: TabularOntologyRunHealth;
  /** Queued runs of every tenant ahead of this one on the shared worker; null unless queued. */
  queue_position?: number | null;
  /** About how many seconds until a queued run starts; a lower bound. */
  estimated_wait_seconds?: number | null;
  /** The earlier load whose results this run kept because its source rows had not changed. */
  unchanged_input_of_run_id?: string | null;
  property_index?: {
    status: string;
    stage?: string;
    rows_processed?: number;
    rows_total?: number;
    active_stage_started_at?: string | null;
    active_stage_heartbeat_at?: string | null;
    completed_at?: string | null;
    health?: TabularOntologyRunHealth;
    telemetry?: {
      property_operations?: Record<
        string,
        {
          calls?: number;
          failed_calls?: number;
          statement_rows?: number;
          committed_rows?: number;
        }
      >;
    };
    error?: string | null;
  } | null;
}

export interface TabularOntologyRunHealth {
  phase: string;
  stalled: boolean;
  lease_live: boolean;
  seconds_since_progress: number | null;
  seconds_since_heartbeat: number | null;
  deadline_at: string | null;
  seconds_remaining: number | null;
  attempt_count: number;
  max_attempts: number;
  blocked_reason: string | null;
  failure_kind: string | null;
  work_units_done: number;
  work_units_total: number | null;
  work_unit: string;
}

export interface ProjectTabularOntologyRun extends TabularOntologyRun {
  mapping_name: string;
  datatable_name: string;
}

export type TabularMappingPurgeScope = "all" | "links";

export interface TabularOntologyMappingPurgeRun {
  id: string;
  project_id: string;
  mapping_id: string;
  datatable_id: string;
  mapping_name: string;
  requested_by: string | null;
  dry_run: boolean;
  /** "all" removes every output only this mapping supports; "links" only its relationships. */
  scope: TabularMappingPurgeScope;
  preview_run_id: string | null;
  status: string;
  stage: string;
  progress: Record<string, unknown>;
  counts: Record<string, number>;
  error: string | null;
  started_at: string | null;
  completed_at: string | null;
  cancel_requested_at: string | null;
  cancel_requested_by: string | null;
  lease_expires_at: string | null;
  created_at: string;
  updated_at: string;
}

/** Terminal statuses: polling stops here. */
export const TABULAR_RUN_TERMINAL = [
  "completed",
  "completed_with_errors",
  "failed",
  "cancelled",
];

/**
 * Statuses that mean the run is still in flight.
 *
 * `stalled` belongs here. It is not a terminal state and it does not stop the
 * worker: it means the run is alive but nothing has moved for longer than the
 * declared window. Leaving it out is worse than not having it at all, because
 * the UI would stop polling and stop offering Cancel at exactly the moment
 * the run went wrong, and a wedged run would silently read as finished.
 */
export const TABULAR_RUN_ACTIVE = ["queued", "running", "stalled"];

/** True while a run is still in flight, stalls included. */
export function isTabularRunActive(status: string): boolean {
  return TABULAR_RUN_ACTIVE.includes(status);
}

export function getTabularMaterializationRun(runId: string) {
  return apiFetch<TabularOntologyRun>(
    `/ontology/tabular/materialization-runs/${runId}`,
  );
}

export function cancelTabularMaterializationRun(runId: string) {
  return apiFetch<TabularOntologyRun>(
    `/ontology/tabular/materialization-runs/${runId}/cancel`,
    { method: "POST" },
  );
}

export function listProjectTabularMaterializationRuns(
  projectId: string,
  limit = 50,
) {
  return apiFetch<ProjectTabularOntologyRun[]>(
    `/projects/${projectId}/ontology/tabular/materialization-runs?limit=${limit}`,
  );
}

export interface TabularOntologyProjectorLastRun {
  id: string;
  status: string;
  projection_run_id: string | null;
  projection_status: string | null;
  stage_statuses: Record<string, unknown>;
  started_at: string;
  completed_at: string | null;
  row_count: number | null;
  entity_count: number | null;
  relationship_count: number | null;
  failed_row_count: number | null;
  counts_unavailable_reason?: string | null;
}

export interface TabularOntologyRelationshipProjectorStatus {
  projector_key: string;
  projector_id: string;
  projector_label: string;
  projection_stage: string;
  relationship_type: string;
  source_columns: string[];
  target_mapping_id: string | null;
  current_target_mapping_id?: string | null;
  target_identity_columns: string[];
  target_entity_type: string | null;
  target_identifier_namespace?: string | null;
  /** The kind of record the source column holds ids of; null when it holds values. */
  source_record_entity_type?: string | null;
  source_record_project_id?: string | null;
  target_project_id?: string | null;
  preview_relationship_count: number | null;
  preview_relationship_count_is_upper_bound: boolean;
  stale_cleanup_scope: string;
  graph_diff_summary: Record<string, unknown>;
}

export interface TabularOntologyProjectorStatus {
  projector_key: string;
  projector_id: string;
  projector_label: string;
  projection_stage: string;
  source_asset_kind: string;
  source_asset_id: string;
  source_materialization_id: string | null;
  graph_eligible: boolean;
  graph_eligible_reason: string;
  policy_id: string;
  policy_mode: string;
  dispatches_on_event: boolean;
  stage_order: string[];
  checkpoint_asset_keys: string[];
  identity_columns: string[];
  aggregation: string;
  schema_current: boolean;
  missing_required_fields: string[];
  validation_errors: string[];
  preview_entity_count: number | null;
  preview_entity_count_is_upper_bound: boolean;
  relationship_mapping_count: number;
  relationship_projectors: TabularOntologyRelationshipProjectorStatus[];
  last_run: TabularOntologyProjectorLastRun | null;
}

export interface TabularDataTableSummary {
  id: string;
  display_name: string;
  pg_table_name: string;
  columns: { name: string; type: string }[];
  row_count?: number;
}

export type AggregationMode =
  | "row_per_entity"
  | "latest_per_identity"
  | "aggregate_per_identity"
  | "time_series";

export interface AggregationOption {
  aggregation: AggregationMode;
  label: string;
  description: string;
  predicted_entity_count: number;
  required_fields: string[];
}

export interface AggregationOptions {
  row_count: number;
  distinct_identity_count: number | null;
  options: AggregationOption[];
  recommended: AggregationMode;
  recommended_reason: string;
  connector_display_name: string | null;
}

export function getAggregationOptions(
  tableId: string,
  identityColumns: string[],
) {
  const params = new URLSearchParams();
  for (const column of identityColumns) {
    params.append("identity_columns", column);
  }
  return apiFetch<AggregationOptions>(
    `/tables/${tableId}/ontology/aggregation-options?${params.toString()}`,
  );
}

export function createTabularOntologyProposal(
  projectId: string,
  tableId: string,
  options:
    | boolean
    | {
        refreshProfile?: boolean;
        useLLM?: boolean;
        requireLLM?: boolean;
      } = {},
) {
  const normalized =
    typeof options === "boolean" ? { refreshProfile: options } : options;
  return apiFetch<TabularOntologyProposal>(
    `/projects/${projectId}/ontology/tabular/proposals`,
    {
      method: "POST",
      body: JSON.stringify({
        datatable_id: tableId,
        refresh_profile: normalized.refreshProfile ?? false,
        use_llm: normalized.useLLM ?? false,
        require_llm: normalized.requireLLM ?? false,
      }),
    },
  );
}

export function createTabularOntologyMapping(
  projectId: string,
  tableId: string,
  mappingConfig: Record<string, unknown>,
) {
  return apiFetch<TabularOntologyMapping>(
    `/projects/${projectId}/ontology/tabular/mappings`,
    {
      method: "POST",
      body: JSON.stringify({
        datatable_id: tableId,
        mapping_config: mappingConfig,
      }),
    },
  );
}

export function approveTabularOntologyProposal(
  proposalId: string,
  mappingConfig: Record<string, unknown>,
) {
  return apiFetch<TabularOntologyMapping>(
    `/ontology/tabular/proposals/${proposalId}/approve`,
    {
      method: "POST",
      body: JSON.stringify({ mapping_config: mappingConfig }),
    },
  );
}

export function listTabularOntologyMappings(
  projectId: string,
  tableId?: string,
  includeArchived = false,
  signal?: AbortSignal,
) {
  const params = new URLSearchParams();
  if (tableId) params.set("datatable_id", tableId);
  if (includeArchived) params.set("include_archived", "true");
  const qs = params.toString();
  return apiFetch<TabularOntologyMapping[]>(
    `/projects/${projectId}/ontology/tabular/mappings${qs ? `?${qs}` : ""}`,
    { signal },
  );
}

export function createTabularMappingPurgeRun(
  mappingId: string,
  options: {
    dryRun: boolean;
    scope: TabularMappingPurgeScope;
    confirmMappingName?: string;
    previewRunId?: string;
  },
) {
  return apiFetch<TabularOntologyMappingPurgeRun>(
    `/ontology/tabular/mappings/${mappingId}/purge-runs`,
    {
      method: "POST",
      body: JSON.stringify({
        dry_run: options.dryRun,
        scope: options.scope,
        confirm_mapping_name: options.confirmMappingName,
        preview_run_id: options.previewRunId,
      }),
    },
  );
}

export function getTabularOntologyMapping(mappingId: string) {
  return apiFetch<TabularOntologyMapping>(
    `/ontology/tabular/mappings/${mappingId}`,
  );
}

export function tabularEntityMappingId(projectorId: string): string | null {
  const prefix = "tabular_entity_projector:";
  if (!projectorId.startsWith(prefix)) return null;
  const mappingId = projectorId.slice(prefix.length);
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(
    mappingId,
  )
    ? mappingId
    : null;
}

export function getTabularMappingPurgeRun(runId: string) {
  return apiFetch<TabularOntologyMappingPurgeRun>(
    `/ontology/tabular/mapping-purge-runs/${runId}`,
  );
}

export function cancelTabularMappingPurgeRun(runId: string) {
  return apiFetch<TabularOntologyMappingPurgeRun>(
    `/ontology/tabular/mapping-purge-runs/${runId}/cancel`,
    { method: "POST" },
  );
}

export function listProjectTabularDataTables(projectId: string) {
  return apiFetch<TabularDataTableSummary[]>(
    `/tables?project_id=${encodeURIComponent(projectId)}`,
  );
}

export function materializeTabularOntologyMapping(mappingId: string) {
  return apiFetch<TabularOntologyRun>(
    `/ontology/tabular/mappings/${mappingId}/materialize`,
    {
      method: "POST",
      body: JSON.stringify({}),
    },
  );
}

/** Fetch the selected table directly, without project pagination or maintenance. */
export function getTabularDataTable(tableId: string, signal?: AbortSignal) {
  return apiFetch<TabularDataTableSummary>(
    `/tables/${encodeURIComponent(tableId)}?include_maintenance=false`,
    { signal },
  );
}

/** A registered identifier type an identifier claim can name. */
export interface IdentityNamespaceOption {
  name: string;
  display_name: string;
  tenant_id: string | null;
}

/**
 * One option per name. The registry returns a global row and the tenant's own
 * copy of the same name. Claims resolve to the tenant copy, so it wins here too.
 */
export async function listIdentityNamespaces() {
  const rows = await apiFetch<IdentityNamespaceOption[]>(
    "/admin/identity-namespaces",
  );
  const byName = new Map<string, IdentityNamespaceOption>();
  for (const row of rows) {
    const current = byName.get(row.name);
    if (!current || (current.tenant_id === null && row.tenant_id !== null)) {
      byName.set(row.name, row);
    }
  }
  return [...byName.values()];
}
