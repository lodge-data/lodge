import { apiFetch } from "@/api/client";

import type {
  ManagedPipelineDefinition,
  ManagedPipelineGraph,
  FunctionDryRunResult,
  FunctionRead,
} from "./managedPipelineTypes";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

/**
 * Terminal statuses for a ManagedPipelineRun. Mirrors
 * ``backend/api/admin_managed_pipelines.py::_RUN_TERMINAL_STATUSES``.
 * Adding a status to one side requires the same to the other.
 */
export const RUN_TERMINAL_STATUSES = new Set([
  "succeeded",
  "failed",
  "blocked",
  "cancelled",
  "skipped",
]);

/**
 * One ``error_samples[]`` entry from ``ManagedPipelineRunNode``. The
 * shape grew an optional ``traceback`` / ``kind`` / ``where`` in PR
 * 'streaming Pipelines UX' to support the click-to-expand failure block;
 * older runs keep the message-only shape and still render fine.
 */
export interface ManagedPipelineRunNodeErrorSample {
  /** Raw worker diagnostic text from the backend. Render verbatim; it is
   * not translatable copy and can contain ICU-hostile braces. */
  message: string;
  row_index?: number;
  kind?: string;
  where?: string;
  traceback?: string;
  /** Set when the user fixes the failure in settings, e.g. `ai_not_configured`. */
  error_code?: string;
}

export interface ManagedPipelineRunNodeRead {
  id: string;
  run_id: string;
  definition_id: string;
  project_id: string;
  node_id: string | null;
  node_key: string;
  node_type: string;
  status: string;
  attempt_count: number;
  input_fingerprints: Record<string, unknown>;
  output_assets: Array<Record<string, unknown>>;
  /** Per-node metrics. Shape varies by node_type:
   *  - connector_sync: { total_files, processed_files, skipped_files, failed_files, total_known?, phase?, status_message? }
   *    total_known is false while a source is still finding what it will read; total_files is then the count found so far.
   *  - transform_run:  { row_count?, phase?, kind?, operation_kind? }
   */
  counts: Record<string, unknown>;
  error_samples: ManagedPipelineRunNodeErrorSample[];
  skipped_reason: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
  /** Why the step's counts, fingerprints, skip reason and failure samples are
   * withheld: "inputs_not_verified" (no input receipt), or the run's reason
   * when the whole run is withheld. */
  content_withheld_reason?: RunContentWithheldReason | null;
  /** Fixable cause of a failed or blocked step, e.g. `ai_not_configured`.
   *  Kept when the samples are withheld or omitted from status reads. */
  error_code?: string | null;
}

export const RUN_CONTENT_WITHHELD_REASONS = [
  "inputs_not_verified",
  "access_refreshing",
  "inputs_not_readable",
] as const;

export type RunContentWithheldReason = (typeof RUN_CONTENT_WITHHELD_REASONS)[number];

export function isRunContentWithheldReason(
  value: unknown,
): value is RunContentWithheldReason {
  return (RUN_CONTENT_WITHHELD_REASONS as readonly unknown[]).includes(value);
}

export interface ManagedPipelineRunRead {
  details_loaded?: boolean;
  content_withheld?: boolean;
  /** "access_refreshing": the run's tables are hidden while their access is
   * recalculated, and its details return on their own. "inputs_not_readable":
   * the reader cannot read content the run saved. */
  content_withheld_reason?: RunContentWithheldReason | null;
  id: string;
  definition_id: string;
  project_id: string;
  project_branch_id: string | null;
  trigger_id: string | null;
  run_key: string;
  definition_version: number;
  trigger_reason: string;
  status: string;
  actor_id: string | null;
  service_identity: string | null;
  input_fingerprints: Record<string, unknown>;
  output_assets: Array<Record<string, unknown>>;
  aggregate_counts: Record<string, unknown>;
  terminal_error_summary: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
  nodes: ManagedPipelineRunNodeRead[];
  /** Fixable cause of a failed or blocked run, from its steps. */
  error_code?: string | null;
}

/** Snapshot shape sent over the SSE stream. Equal to
 *  ``ManagedPipelineRunRead`` plus the Redis cancel flag the API
 *  attaches per snapshot. */
export interface ManagedPipelineRunSnapshot extends ManagedPipelineRunRead {
  cancel_requested?: boolean;
}

export type ManagedPipelineOutputDownloadFormat =
  | "csv"
  | "docx"
  | "html"
  | "json"
  | "md"
  | "original"
  | "pdf"
  | "txt"
  | "xlsx";

export interface ManagedPipelineOutputDownloadOption {
  format: ManagedPipelineOutputDownloadFormat;
  label: LocalizedText;
}

export function pipelineOutputDownloadUrl(
  runId: string,
  nodeKey: string,
  outputIndex: number,
  format: ManagedPipelineOutputDownloadFormat,
): string {
  return `/api/admin/pipelines/runs/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(
    nodeKey,
  )}/outputs/${outputIndex}/download?format=${encodeURIComponent(format)}`;
}

export function pipelineOutputInlineUrl(
  runId: string,
  nodeKey: string,
  outputIndex: number,
  format: ManagedPipelineOutputDownloadFormat,
): string {
  return `${pipelineOutputDownloadUrl(runId, nodeKey, outputIndex, format)}&inline=true`;
}

export function fetchPipelineOutputJsonRows(
  runId: string,
  nodeKey: string,
  outputIndex: number,
) {
  return apiFetch<Array<Record<string, unknown>>>(
    `/admin/pipelines/runs/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(
      nodeKey,
    )}/outputs/${outputIndex}/download?format=json&inline=true`,
  );
}

export function pipelineOutputDownloadOptions(
  output: Record<string, unknown>,
): ManagedPipelineOutputDownloadOption[] {
  const kind = output.asset_kind;
  if (kind === "datatable") {
    return [
      { format: "csv", label: defineText("CSV") },
      { format: "xlsx", label: defineText("XLSX") },
      { format: "json", label: defineText("JSON") },
    ];
  }
  if (kind === "document_workspace") {
    if (output.materialized === false || typeof output.asset_id !== "string") {
      return [
        { format: "pdf", label: defineText("PDF") },
        { format: "docx", label: defineText("DOCX") },
        { format: "txt", label: defineText("TXT") },
        { format: "md", label: defineText("Markdown") },
        { format: "json", label: defineText("Manifest") },
      ];
    }
    return [
      { format: "docx", label: defineText("DOCX") },
      { format: "pdf", label: defineText("PDF") },
      { format: "txt", label: defineText("TXT") },
      { format: "html", label: defineText("HTML") },
      { format: "md", label: defineText("Markdown") },
    ];
  }
  if (kind === "file") {
    // Delivered files carry an asset id. Legacy run manifests may retain an
    // inline payload or source asset id and remain downloadable.
    const hasBinary =
      typeof output.asset_id === "string" ||
      typeof output.content_base64 === "string" ||
      typeof output.source_asset_id === "string";
    const hasText =
      typeof output.preview_text === "string" && output.preview_text.length > 0;
    const docxPreview = isDocxFileOutput(output) && hasBinary;
    return [
      ...(hasBinary
        ? [{ format: "original" as const, label: defineText("Original") }]
        : []),
      ...(docxPreview
        ? [{ format: "pdf" as const, label: defineText("PDF") }]
        : []),
      ...(hasText
        ? [{ format: "txt" as const, label: defineText("TXT") }]
        : []),
      { format: "json", label: defineText("Manifest") },
    ];
  }
  if (kind === "document") {
    const hasBinary =
      typeof output.asset_id === "string" ||
      typeof output.content_base64 === "string";
    return [
      ...(hasBinary
        ? [{ format: "original" as const, label: defineText("Original") }]
        : []),
      { format: "pdf", label: defineText("PDF") },
      { format: "docx", label: defineText("DOCX") },
      { format: "txt", label: defineText("TXT") },
      { format: "md", label: defineText("Markdown") },
      { format: "json", label: defineText("Manifest") },
    ];
  }
  return [{ format: "json", label: defineText("Manifest") }];
}

const DOCX_CONTENT_TYPE =
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document";

function isDocxFileOutput(output: Record<string, unknown>): boolean {
  const contentType =
    typeof output.content_type === "string" ? output.content_type : "";
  const filename = typeof output.filename === "string" ? output.filename : "";
  return (
    contentType === DOCX_CONTENT_TYPE ||
    filename.toLowerCase().endsWith(".docx")
  );
}

export interface DownstreamSweepStatusRead {
  sweep_id:
    | "chunk_embed"
    | "vector_index"
    | "opensearch"
    | "ontology_projection";
  label: LocalizedText;
  applicable: boolean;
  /** ``fresh`` (caught up), ``stale`` (behind), ``unknown``, or ``failed``. */
  status: "fresh" | "stale" | "unknown" | "failed";
  reason: string | null;
  last_run_at: string | null;
  next_run_at: string | null;
  events_behind: number | null;
}

export interface ManagedPipelineWritebackEffectRead {
  id: string;
  run_id: string;
  run_node_id: string;
  definition_id: string;
  project_id: string;
  effect_key: string;
  status: string;
  target_kind: string;
  target_id: string | null;
  artifact_kind: string | null;
  artifact_id: string | null;
  payload: Record<string, unknown>;
  result: Record<string, unknown>;
  attempt_count: number;
  last_status_code: number | null;
  last_error: string | null;
  approved_by: string | null;
  approved_at: string | null;
  cancelled_by: string | null;
  cancelled_at: string | null;
  sent_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ManagedPipelineRunStartPayload {
  trigger_key?: string;
  run_key?: string;
  input_fingerprints?: Record<string, unknown>;
  target_node_keys?: string[];
  start_node_keys?: string[];
  include_downstream?: boolean;
  test_case_id?: string;
}

export function listManagedPipelineRuns(
  params: {
    projectId?: string;
    definitionId?: string;
    limit?: number;
    includeDetails?: boolean;
  } = {},
  signal?: AbortSignal,
) {
  const query = new URLSearchParams();
  if (params.projectId) query.set("project_id", params.projectId);
  if (params.definitionId) query.set("definition_id", params.definitionId);
  if (params.limit) query.set("limit", String(params.limit));
  if (params.includeDetails === false) query.set("include_details", "false");
  const suffix = query.toString();
  return apiFetch<ManagedPipelineRunRead[]>(
    `/admin/pipelines/runs${suffix ? `?${suffix}` : ""}`,
    { signal },
  );
}

export function getManagedPipelineDefinition(definitionId: string) {
  return apiFetch<ManagedPipelineDefinition>(
    `/admin/pipelines/definitions/${definitionId}`,
  );
}

// The editor needs node contracts; the profile requests full supporting details.
export function getManagedPipelineGraph(
  definitionId: string,
  { view = "canvas" }: { view?: "canvas" | "full" } = {},
) {
  return apiFetch<ManagedPipelineGraph>(
    `/admin/pipelines/definitions/${definitionId}/graph?view=${view}`,
  );
}

export function listFunctionsForDefinition(definitionId: string) {
  return apiFetch<FunctionRead[]>(
    `/ontology/functions/by-definition/${definitionId}`,
  );
}

export function archiveFunction(functionId: string) {
  return apiFetch<FunctionRead>(`/ontology/functions/${functionId}`, {
    method: "PATCH",
  });
}

export function updateFunctionSource(functionId: string, sourceCode: string) {
  return apiFetch<FunctionRead>(`/ontology/functions/${functionId}/source`, {
    method: "PATCH",
    body: JSON.stringify({ source_code: sourceCode }),
  });
}

export function dryRunFunction(
  functionId: string,
  payload: {
    source_code?: string;
    settings?: Record<string, unknown>;
    inputs?: Array<Record<string, unknown>>;
  },
) {
  return apiFetch<FunctionDryRunResult>(
    `/ontology/functions/${functionId}/dry-run`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export function getManagedPipelineRun(runId: string, signal?: AbortSignal) {
  return apiFetch<ManagedPipelineRunRead>(
    `/admin/pipelines/runs/${runId}?include_unavailable=true`,
    { signal },
  );
}

export function startManagedPipelineRun(
  definitionId: string,
  payload: ManagedPipelineRunStartPayload = {},
) {
  return apiFetch<ManagedPipelineRunRead>(
    `/admin/pipelines/definitions/${definitionId}/runs`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

/** Start a live run of a webhook trigger with typed inputs, as if it fired.
 * Re-sending the same `event_id` with the same inputs returns the first run. */
export function startManagedPipelineTriggerRun(
  definitionId: string,
  triggerKey: string,
  payload: { payload: Record<string, unknown>; event_id?: string },
) {
  return apiFetch<ManagedPipelineRunRead>(
    `/admin/pipelines/definitions/${definitionId}/triggers/${encodeURIComponent(triggerKey)}/runs`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export function cancelManagedPipelineRun(runId: string) {
  return apiFetch<{ status: string }>(`/admin/pipelines/runs/${runId}/cancel`, {
    method: "POST",
  });
}

export function pauseLiveManagedPipelineRun(runId: string) {
  return apiFetch<{
    status: string;
    trigger_id: string;
    cancelled_run_ids: string[];
  }>(`/admin/pipelines/runs/${runId}/pause-live`, {
    method: "POST",
  });
}

export function resumeLiveManagedPipelineTrigger(
  definitionId: string,
  triggerId: string,
) {
  return apiFetch<ManagedPipelineRunRead>(
    `/admin/pipelines/definitions/${definitionId}/triggers/${triggerId}/resume-live`,
    {
      method: "POST",
    },
  );
}

export function fetchDownstreamFreshness(runId: string) {
  return apiFetch<DownstreamSweepStatusRead[]>(
    `/admin/pipelines/runs/${runId}/downstream-freshness`,
  );
}

export function listManagedPipelineRunWritebacks(runId: string) {
  return apiFetch<ManagedPipelineWritebackEffectRead[]>(
    `/admin/pipelines/runs/${runId}/writebacks`,
  );
}

export function approveManagedPipelineWriteback(effectId: string) {
  return apiFetch<ManagedPipelineWritebackEffectRead>(
    `/admin/pipelines/writebacks/${effectId}/approve`,
    { method: "POST" },
  );
}

export function cancelManagedPipelineWriteback(effectId: string) {
  return apiFetch<ManagedPipelineWritebackEffectRead>(
    `/admin/pipelines/writebacks/${effectId}/cancel`,
    { method: "POST" },
  );
}

export function retryManagedPipelineWriteback(effectId: string) {
  return apiFetch<ManagedPipelineWritebackEffectRead>(
    `/admin/pipelines/writebacks/${effectId}/retry`,
    { method: "POST" },
  );
}

/** Wire-format mirror of ``backend.models.managed_pipeline.ManagedPipelineRunEventKind``.
 *  Adding a new kind on the backend without updating this union turns
 *  into a compile error in ``formatEventMessage`` and friends, which
 *  is what we want. */
export type ManagedPipelineRunEventKind =
  | "run.started"
  | "run.succeeded"
  | "run.failed"
  | "run.cancelled"
  | "node.started"
  | "node.succeeded"
  | "node.failed"
  | "node.skipped"
  | "node.cancelled"
  | "node.progress";

/** Lifecycle event persisted to ``managed_pipeline_run_events`` by
 *  ``advance_pipeline_run``. Used to reconstruct the activity log on
 *  a cold page-load of a historic run. */
export interface ManagedPipelineRunEventRead {
  id: string;
  run_id: string;
  project_id: string;
  node_key: string | null;
  kind: ManagedPipelineRunEventKind;
  payload: Record<string, unknown>;
  emitted_at: string;
}

/** A run's newest events, oldest first. Pass ``before`` (the oldest event id
 *  already shown) to read the page that precedes it. */
export function listPipelineRunEvents(
  runId: string,
  {
    limit = 500,
    before,
    nodeKey,
  }: { limit?: number; before?: string; nodeKey?: string } = {},
) {
  const params = new URLSearchParams({ limit: String(limit) });
  if (before) params.set("before", before);
  if (nodeKey) params.set("node_key", nodeKey);
  return apiFetch<ManagedPipelineRunEventRead[]>(
    `/admin/pipelines/runs/${runId}/events?${params.toString()}`,
  );
}

/**
 * Build a relative URL for the managed-pipeline-run SSE stream. The
 * client passes this to ``new EventSource(url)`` directly; ``BASE_URL``
 * (defaulting to ``/api``) is honoured for consistency with
 * ``apiFetch``.
 */
export function managedPipelineRunStreamUrl(runId: string): string {
  // Same prefix logic as ``apiFetch``. EventSource doesn't go through
  // our fetch wrapper, so we recompute the base path here.
  const base = (import.meta.env.VITE_API_URL as string | undefined) ?? "/api";
  return `${base}/admin/pipelines/runs/${runId}/stream`;
}
