import { apiFetch } from "@/api/client";

import type { CompletenessQueueHealth } from "./types";

// ---------------------------------------------------------------------------
// Extraction-batch job-control + live-status API client.
//
// Mirrors ``backend/api/admin_ontology/extraction_batches`` (mounted under
// ``/admin/ontology/extraction-batches``) and the cheap poll target
// ``backend/api/admin_ontology/live_status`` (``/admin/ontology/status``).
// ``apiFetch`` prepends ``/api``.
// ---------------------------------------------------------------------------

export type ExtractionScopeKind = "all" | "stale" | "never_run" | "selected";

export type ExtractionBatchStatus =
  | "queued"
  | "running"
  | "paused"
  | "completed"
  | "cancelled"
  | "failed";

/** Statuses where the runner may still advance, so the console keeps polling. */
export const EXTRACTION_LIVE_STATUSES: ExtractionBatchStatus[] = [
  "queued",
  "running",
  "paused",
];

export function isExtractionBatchLive(status: string): boolean {
  return (EXTRACTION_LIVE_STATUSES as string[]).includes(status);
}

/** Snapshotted throughput knobs (always fully populated on a read). */
export interface ExtractionBatchConfig {
  concurrency: number;
  chunk_size_tokens: number;
  rate_limit_stop: number;
  project_relationships: boolean;
}

/** Optional per-batch overrides; omitted fields fall back to server defaults. */
export interface ExtractionBatchConfigInput {
  concurrency?: number;
  chunk_size_tokens?: number;
  rate_limit_stop?: number;
  project_relationships?: boolean;
}

/**
 * Live-editable knobs on a non-terminal batch (PATCH /{id}/config). Only the
 * fields present are merged into the batch's config; the runner picks the
 * change up at its next wave. Chunk size is deliberately not editable mid-run.
 */
export interface ExtractionBatchConfigUpdate {
  concurrency?: number;
  rate_limit_stop?: number;
}

export interface ExtractionBatchRead {
  id: string;
  project_id: string;
  status: ExtractionBatchStatus;
  scope_kind: ExtractionScopeKind;
  config: ExtractionBatchConfig;
  total_documents: number;
  succeeded: number;
  failed: number;
  skipped: number;
  processed: number;
  rate_limit_hits: number;
  last_error: string | null;
  started_at: string | null;
  completed_at: string | null;
  heartbeat_at: string | null;
  created_at: string;
  updated_at: string;
  progress: number;
  throughput_per_min: number;
  eta_seconds: number | null;
}

export interface CreateExtractionBatchPayload {
  project_id: string;
  scope_kind: ExtractionScopeKind;
  document_ids?: string[];
  config?: ExtractionBatchConfigInput;
}

const BASE_PATH = "/admin/ontology/extraction-batches";

export function createExtractionBatch(payload: CreateExtractionBatchPayload) {
  return apiFetch<ExtractionBatchRead>(BASE_PATH, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function pauseExtractionBatch(id: string) {
  return apiFetch<ExtractionBatchRead>(`${BASE_PATH}/${id}/pause`, {
    method: "POST",
  });
}

export function resumeExtractionBatch(id: string) {
  return apiFetch<ExtractionBatchRead>(`${BASE_PATH}/${id}/resume`, {
    method: "POST",
  });
}

export function cancelExtractionBatch(id: string) {
  return apiFetch<ExtractionBatchRead>(`${BASE_PATH}/${id}/cancel`, {
    method: "POST",
  });
}

export function updateExtractionBatchConfig(
  id: string,
  payload: ExtractionBatchConfigUpdate,
) {
  return apiFetch<ExtractionBatchRead>(`${BASE_PATH}/${id}/config`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function extractionScopePreview(params: {
  projectId: string;
  scopeKind: ExtractionScopeKind;
  documentIds?: string[];
  signal?: AbortSignal;
}) {
  const query = new URLSearchParams({
    project_id: params.projectId,
    scope_kind: params.scopeKind,
  });
  for (const id of params.documentIds ?? []) {
    query.append("document_ids", id);
  }
  return apiFetch<{ count: number }>(
    `${BASE_PATH}/scope-preview?${query.toString()}`,
    params.signal ? { signal: params.signal } : {},
  );
}

/** Projection-run liveness for the project (one grouped aggregate). */
export interface OntologyLiveStatusRuns {
  running: number;
  latest_started_at: string | null;
  latest_completed_at: string | null;
}

/** Last completed network build; null means no completed build is available. */
export interface OntologyLiveStatusGraph {
  entities: number | null;
  relationships: number | null;
}

export interface OntologyLiveStatusTabularMaterializations {
  queued: number;
  running: number;
  stalled: number;
  latest_updated_at: string | null;
}

/** Project-level extraction funnel: the stamped funnel integers of each
 * document's latest funnel-stamped run, summed server-side. */
export interface OntologyProjectFunnel {
  documents: number;
  records_extracted: number;
  records_parsed: number;
  entities_bound: number;
  entities_unbound: number;
  relations_parsed: number;
  edges_created: number;
}

/**
 * ``GET /admin/ontology/status`` payload: the ~1KB snapshot both console polls
 * consume instead of the heavy completeness payload. ``batch`` is the
 * project's latest non-terminal extraction batch (else the most recent one).
 * ``funnel`` is populated only when the request asks for it.
 */
export interface OntologyLiveStatus {
  project_id: string;
  batch: ExtractionBatchRead | null;
  queue: CompletenessQueueHealth;
  runs: OntologyLiveStatusRuns;
  tabular_materializations: OntologyLiveStatusTabularMaterializations;
  graph: OntologyLiveStatusGraph;
  funnel: OntologyProjectFunnel | null;
  generated_at: string;
}

export function fetchOntologyLiveStatus(
  projectId: string,
  options?: { includeFunnel?: boolean; signal?: AbortSignal },
) {
  const query = new URLSearchParams({ project_id: projectId });
  if (options?.includeFunnel) query.set("include_funnel", "1");
  return apiFetch<OntologyLiveStatus>(
    `/admin/ontology/status?${query.toString()}`,
    options?.signal ? { signal: options.signal } : undefined,
  );
}
