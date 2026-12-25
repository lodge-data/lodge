import type { ModelRun, ModelRunKind } from "./modelRunTypes";
export type { ModelRun, ModelRunKind, ModelRunStatus } from "./modelRunTypes";
import { apiFetch } from "@/api/client";
import { libraryFolderHeaders } from "@/api/libraryFolder";
import { ApiRequestError } from "@/api/response";
import { fetchAvailableHistory } from "@/modules/models/historyApi";

export type ModelTaskType = "classification" | "regression" | "video_events";
export interface ModelAsset {
  id: string;
  project_id: string;
  project_branch_id: string | null;
  name: string;
  description: string | null;
  task_type: ModelTaskType;
  /** Null for a video events model, which has no predicted column. */
  target_column: string | null;
  entity_key_column: string | null;
  event_time_column: string | null;
  input_schema: {
    columns?: Array<{ name: string; type?: string; dtype?: string }>;
    type?: string;
    items?: { type?: string; required?: string[]; properties?: Record<string, { type?: string }> };
  };
  output_schema: {
    columns?: Array<{ name: string; type?: string; dtype?: string }>;
  };
  training_spec: Record<string, unknown>;
  release_policy: Record<string, unknown>;
  config_version: number;
  created_at: string;
  updated_at: string;
}

export interface ProjectModelTable {
  id: string;
  display_name: string;
  columns: Array<{ name: string; type?: string }>;
  row_count?: number;
  live_transaction_id: string | null;
}

export interface ModelComputeOption {
  id: string;
  display_name: string;
  provider: string;
  region: string;
  instance_type: string;
  tier: "standard" | "spot";
  gpu_count_per_instance: number;
  runner_kind: "builtin_tabular" | "approved_custom";
  code_id: string;
  environment_id: string;
  max_instances: number;
  max_runtime_seconds: number;
  hourly_rate_microusd: number;
  quota_name: string;
  cores_per_instance: number;
  capacity_check: "at_submission";
  /** Self-hosted profiles: the runner label and enabled runners online now. */
  runner_label?: string | null;
  runners_online?: number | null;
}

export interface ModelComputeCapacity {
  policy_id: string;
  policy_scope: "project" | "tenant";
  month_start: string;
  monthly_budget_microusd: number;
  monthly_committed_microusd: number;
  monthly_remaining_microusd: number;
  per_run_limit_microusd: number;
  active_runs: number;
  max_concurrent_runs: number;
  active_gpu_runs: number;
  max_concurrent_gpu_runs: number;
  profiles: ModelComputeOption[];
}

export interface ModelVersion {
  id: string;
  model_id: string;
  version: number;
  state: "candidate" | "approved" | "retired";
  runtime_kind: string;
  source_kind: "training_run" | "managed_import" | "uploaded_artifact";
  training_run_id: string | null;
  artifact_sha256: string;
  artifact_size_bytes: number;
  manifest_sha256: string;
  environment_lock_sha256: string | null;
  metrics_summary: Record<string, unknown>;
  /** The runner's resolved algorithm; empty for older versions and imports. */
  training_summary: {
    requested_algorithm?: string;
    algorithm?: string;
    parameters?: Record<string, unknown>;
    bundle?: {
      filename: string;
      format: string;
      entrypoint: string[];
      entrypoints?: Partial<Record<ModelRunKind, string[]>>;
      /** "editor" for a version built from the model's source, "runner_training" for a trained one. */
      source?: string;
    };
  };
  input_schema?: {
    inputs?: Record<string, "video" | "datatable">;
    /** What a runner can do with this version's bundle; absent on versions before evaluation. */
    run_kinds?: ModelRunKind[];
  };
  approval_evaluation_run_id: string | null;
  approved_at: string | null;
  approved_by?: string | null;
  approval_note?: string | null;
  created_at: string;
}

export interface ModelRelease {
  id: string;
  model_id: string;
  model_version_id: string;
  channel: string;
  released_at: string;
  superseded_at: string | null;
}

export interface ModelServingProfile {
  id: string;
  name: string;
  display_name: string;
  provider: string;
  region: string;
  runtime_kind: "builtin_tabular" | "lodge_m1_extractor" | "lodge_m2_encoder" | "lodge_m3_resolver";
  workload_profile_name: string;
  accelerator_name: string | null;
  accelerator_count: number;
  accelerator_memory_mib: number;
  cpu_millicores: number;
  memory_mib: number;
  max_replicas: number;
  concurrent_requests: number;
  request_timeout_seconds: number;
  max_request_rows: number;
  max_request_bytes: number;
  request_cost_ceiling_microusd: number;
  gpu_rate_microusd_per_second: number;
  rate_source: string;
  rate_updated_at: string | null;
}

export interface ModelServingCapacity {
  policy_id: string;
  policy_scope: "project" | "tenant";
  month_start: string;
  monthly_budget_microusd: number;
  monthly_committed_microusd: number;
  monthly_remaining_microusd: number;
  active_deployments: number;
  max_active_deployments: number;
  concurrent_requests: number;
  max_concurrent_requests: number;
  requests_last_minute: number;
  max_requests_per_minute: number;
  requests_today: number;
  max_requests_per_day: number;
  profiles: ModelServingProfile[];
}

export interface ModelDeployment {
  id: string;
  model_id: string;
  model_version_id: string;
  model_release_id: string;
  project_id: string;
  serving_profile_id: string;
  channel: string;
  status:
    "queued" | "provisioning" | "ready" | "stopping" | "stopped" | "failed";
  phase: string;
  progress: Record<string, unknown>;
  provider: string;
  region: string;
  min_replicas: 0;
  max_replicas: number;
  accrued_cost_microusd: number;
  actual_cost_microusd: number | null;
  cost_currency: string;
  cost_reconciliation_status: string;
  cancel_requested_at: string | null;
  provisioned_at: string | null;
  stopped_at: string | null;
  terminal_error_code: string | null;
  terminal_error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface ModelInferenceResult {
  request_id: string;
  deployment_id: string;
  model_version_id: string;
  status: string;
  predictions: Array<Record<string, unknown>>;
  telemetry: Record<string, unknown>;
  accrued_cost_microusd: number;
  input_sha256: string;
  output_sha256: string;
}

export type ModelCardReviewStatus = "draft" | "in_review" | "approved";
export type ModelRiskRating = "low" | "medium" | "high" | "critical";

export interface ModelCard {
  id: string | null;
  model_id: string;
  model_version_id: string | null;
  project_id: string;
  project_branch_id: string | null;
  revision: number;
  review_status: ModelCardReviewStatus;
  risk_rating: ModelRiskRating;
  summary: string;
  intended_uses: string[];
  out_of_scope_uses: string[];
  limitations: string[];
  ethical_considerations: string[];
  owners: string[];
  review_notes: string | null;
  tags: string[];
  /** The version's technical documentation (Markdown): usage, inputs and outputs, evaluation. */
  documentation_markdown: string | null;
  evidence_snapshot: {
    schema: string;
    captured_at: string;
    model: Record<string, unknown>;
    versions: Array<Record<string, unknown>>;
    runs: Array<Record<string, unknown>>;
    releases: Array<Record<string, unknown>>;
    deployments: Array<Record<string, unknown>>;
    /** Saved entries left out because their original inputs no longer verify. */
    withheld?: { versions?: number; runs?: number };
  };
  hf_metadata: Record<string, unknown>;
  readme_markdown: string;
  created_by: string | null;
  approved_by: string | null;
  approved_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export type ModelCardWrite = Pick<
  ModelCard,
  | "model_version_id"
  | "review_status"
  | "risk_rating"
  | "summary"
  | "intended_uses"
  | "out_of_scope_uses"
  | "limitations"
  | "ethical_considerations"
  | "owners"
  | "review_notes"
  | "tags"
  | "documentation_markdown"
>;

export function fetchModels(projectId: string): Promise<ModelAsset[]> {
  return apiFetch<ModelAsset[]>(`/projects/${projectId}/models`);
}

export function fetchModel(modelId: string): Promise<ModelAsset> {
  return apiFetch<ModelAsset>(`/models/${modelId}`);
}

export function updateModel(
  modelId: string,
  body: Partial<
    Pick<
      ModelAsset,
      "name" | "description" | "training_spec" | "release_policy"
    >
  >,
): Promise<ModelAsset> {
  return apiFetch<ModelAsset>(`/models/${modelId}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function fetchModelCard(
  modelId: string,
  modelVersionId?: string,
): Promise<ModelCard> {
  const query = modelVersionId
    ? `?model_version_id=${encodeURIComponent(modelVersionId)}`
    : "";
  return apiFetch<ModelCard>(`/models/${modelId}/model-card${query}`);
}

export function fetchModelCardHistory(modelId: string): Promise<ModelCard[]> {
  return apiFetch<ModelCard[]>(`/models/${modelId}/model-cards`);
}

export function createModelCardRevision(
  modelId: string,
  body: ModelCardWrite,
): Promise<ModelCard> {
  return apiFetch<ModelCard>(`/models/${modelId}/model-cards`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/** Every table in the project, page by page. Without columns the read is much lighter. */
export async function fetchModelTables(
  projectId: string,
  { includeColumns = true }: { includeColumns?: boolean } = {},
): Promise<ProjectModelTable[]> {
  const tables: ProjectModelTable[] = [];
  const pageSize = 500;
  for (;;) {
    const page = await apiFetch<ProjectModelTable[]>(
      `/tables?project_id=${encodeURIComponent(projectId)}&include_columns=${includeColumns}&limit=${pageSize}&offset=${tables.length}`,
    );
    tables.push(...page);
    if (page.length < pageSize) return tables;
  }
}

/** The project's model compute headroom, or null when no compute policy covers the project yet. */
export async function fetchModelComputeCapacity(
  projectId: string,
): Promise<ModelComputeCapacity | null> {
  try {
    return await apiFetch<ModelComputeCapacity>(
      `/projects/${projectId}/model-compute-capacity`,
    );
  } catch (error) {
    if (
      error instanceof ApiRequestError &&
      (error.rawDetail as { code?: unknown } | undefined)?.code === "model_compute_not_configured"
    ) {
      return null;
    }
    throw error;
  }
}

export function fetchModelServingCapacity(
  projectId: string,
): Promise<ModelServingCapacity> {
  return apiFetch<ModelServingCapacity>(
    `/projects/${projectId}/model-serving-capacity`,
  );
}

export function createModel(
  projectId: string,
  body: {
    name: string;
    description?: string;
    task_type: ModelTaskType;
    training_table_id: string;
    training_transaction_id: string;
    target_column: string;
    entity_key_column?: string;
    event_time_column?: string;
    training_spec: Record<string, unknown>;
    release_policy: Record<string, unknown>;
  },
  folderId?: string,
): Promise<ModelAsset> {
  return apiFetch<ModelAsset>(`/projects/${projectId}/models`, {
    method: "POST",
    body: JSON.stringify(body),
    headers: libraryFolderHeaders(folderId),
  });
}

/** Versions that can be verified now. A plain list request refuses as a whole
 *  over one version whose inputs changed; use fetchAvailableHistory to also learn
 *  how many were withheld or are still being checked. */
export async function fetchVerifiedModelVersions(
  modelId: string,
): Promise<ModelVersion[]> {
  return (await fetchAvailableHistory<ModelVersion>(modelId, "versions")).items;
}

export function createModelRun(
  modelId: string,
  body: {
    run_kind: ModelRunKind;
    compute_profile_id?: string;
    requested_instances: number;
    max_runtime_seconds: number;
    inputs: Array<{ role: string; table_id: string; transaction_id: string }>;
    source_model_version_id?: string;
    parameters: Record<string, unknown>;
  },
): Promise<ModelRun> {
  return apiFetch<ModelRun>(`/models/${modelId}/runs`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function cancelModelRun(runId: string): Promise<ModelRun> {
  return apiFetch<ModelRun>(`/model-runs/${runId}/cancel`, { method: "POST" });
}

export function approveModelVersion(
  modelId: string,
  versionId: string,
  evaluationRunId: string,
): Promise<ModelVersion> {
  return apiFetch<ModelVersion>(
    `/models/${modelId}/versions/${versionId}/approve`,
    {
      method: "POST",
      body: JSON.stringify({ evaluation_run_id: evaluationRunId }),
    },
  );
}

export function releaseModelVersion(
  modelId: string,
  versionId: string,
  channel: string,
): Promise<ModelRelease> {
  return apiFetch<ModelRelease>(`/models/${modelId}/releases`, {
    method: "POST",
    body: JSON.stringify({ model_version_id: versionId, channel }),
  });
}

export function fetchModelDeployments(
  modelId: string,
): Promise<ModelDeployment[]> {
  return apiFetch<ModelDeployment[]>(`/models/${modelId}/deployments`);
}

export function createModelDeployment(
  modelId: string,
  body: { channel: string; serving_profile_id?: string },
): Promise<ModelDeployment> {
  return apiFetch<ModelDeployment>(`/models/${modelId}/deployments`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function stopModelDeployment(
  deploymentId: string,
): Promise<ModelDeployment> {
  return apiFetch<ModelDeployment>(`/model-deployments/${deploymentId}/stop`, {
    method: "POST",
  });
}

export function inferWithModelDeployment(
  deploymentId: string,
  rows: Array<Record<string, unknown>>,
  idempotencyKey = crypto.randomUUID(),
  signal?: AbortSignal,
): Promise<ModelInferenceResult> {
  return apiFetch<ModelInferenceResult>(
    `/model-deployments/${deploymentId}/infer`,
    {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      signal,
      body: JSON.stringify({ rows }),
    },
  );
}
