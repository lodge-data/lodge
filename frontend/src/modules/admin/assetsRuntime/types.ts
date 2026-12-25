/** GET /api/admin/assets response shapes — mirror the pydantic
 *  models in backend/api/admin_assets.py. Keep field names in sync;
 *  drift here is silently a runtime crash. */
export interface PartitionShape {
  kind: "dynamic" | "static" | "none";
  name: string | null;
}

export interface AssetRow {
  key: string;
  description: string | null;
  group: string | null;
  deps: string[];
  partitions: PartitionShape;
  policy: MaterializationPolicy;
}

export interface AssetListResponse {
  assets: AssetRow[];
}

export interface PartitionKeysResponse {
  asset_key: string;
  dimension: string | null;
  partition_kind: string;
  keys: string[];
  total_count: number;
  truncated: boolean;
}

export interface MaterializationRow {
  id: string;
  asset_kind: string;
  asset_id: string;
  run_id: string | null;
  emitted_at: string;
  metadata_json: Record<string, unknown> | null;
}

export interface MaterializationsResponse {
  asset_key: string;
  rows: MaterializationRow[];
}

export interface MaterializationPolicy {
  id: string | null;
  asset_key: string;
  enabled: boolean;
  default_freshness_sla_minutes: number | null;
  freshness_sla_minutes: number | null;
  effective_freshness_sla_minutes: number | null;
  downstream_policy: string | null;
  effective_downstream_policy: string;
  created_at: string | null;
  updated_at: string | null;
}

/** POST /api/admin/assets/{key}/materialize response shapes. */
export interface AssetRunResultRow {
  key: string;
  status: "success" | "failed" | "skipped_upstream_failed" | string;
  error: string | null;
  duration_ms: number;
}

export interface MaterializeResponse {
  asset_key: string;
  partition_key: string | null;
  succeeded: number;
  failed: number;
  skipped: number;
  per_asset: AssetRunResultRow[];
}

export interface StaleMaterializationRow {
  asset_kind: string;
  asset_id: string;
  asset_name: string | null;
  project_id: string | null;
  latest_materialized_at: string | null;
  upstream_kind: string;
  upstream_id: string;
  upstream_name: string | null;
  upstream_latest_materialized_at: string;
  edge_type: string;
  repair_asset_key: string | null;
  repair_partition_key: string | null;
}

export interface StaleMaterializationsResponse {
  rows: StaleMaterializationRow[];
  total: number;
  truncated: boolean;
}

export interface AssetGraphExecutionRow {
  id: string;
  asset_key: string;
  partition_key: string | null;
  source: string;
  status: string;
  attempts: number;
  max_attempts: number;
  next_attempt_at: string;
  dead_lettered_at: string | null;
  last_error: string | null;
  last_started_at: string | null;
  last_finished_at: string | null;
  created_at: string;
  retryable: boolean;
  cancellable: boolean;
}

export interface AssetGraphExecutionsResponse {
  rows: AssetGraphExecutionRow[];
  total: number;
  truncated: boolean;
}

export interface AssetGraphOpsDashboardResponse {
  generated_at: string;
  asset_count: number;
  dependency_edge_count: number;
  backfill_capable_asset_count: number;
  dynamic_partition_key_count: number;
  latest_materialized_at: string | null;
  materialization_lag_seconds: number | null;
  stale_node_count: number;
  queued_execution_count: number;
  running_execution_count: number;
  dead_letter_execution_count: number;
  succeeded_execution_count: number;
}
