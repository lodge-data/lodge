import { apiFetch } from "@/api/client";
import { libraryFolderHeaders } from "@/api/libraryFolder";
import {
  createAssetRealtimeSession,
  type RealtimeMode,
  type RealtimeSessionRead,
} from "@/modules/realtime/client";

export interface DependencyGraphNode {
  id: string;
  display_name: string;
  kind: string;
  output_asset_kind: string | null;
  output_asset_id: string | null;
  schedule_cron: string | null;
  archived_at: string | null;
}

export interface DependencyGraphEdge {
  from_transform_id: string;
  to_transform_id: string;
  via_asset_kind: string;
  via_asset_id: string;
}

export interface DependencyGraphResponse {
  nodes: DependencyGraphNode[];
  edges: DependencyGraphEdge[];
}

export async function fetchDependencyGraph(
  projectId: string,
  options: { includeArchived?: boolean; signal?: AbortSignal } = {},
): Promise<DependencyGraphResponse> {
  const params = new URLSearchParams();
  if (options.includeArchived) params.set("include_archived", "true");
  const qs = params.toString();
  const path = `/projects/${projectId}/transforms/dependency-graph${
    qs ? `?${qs}` : ""
  }`;
  return apiFetch<DependencyGraphResponse>(path, { signal: options.signal });
}

// Wire shape for the canonical TransformRead returned by the
// project-scoped list + the standalone /api/transforms/{id} read.
// Subset of the backend's full schema — covers the fields the UI
// actually displays today.
export interface TransformSummary {
  id: string;
  project_id: string;
  display_name: string;
  description: string | null;
  kind: string;
  operation_kind: string;
  operation_config: Record<string, unknown>;
  source_code: string;
  inputs: TransformInput[];
  output_asset_kind: string | null;
  output_asset_id: string | null;
  version: number;
  created_by: string | null;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
  schedule_cron: string | null;
  auto_rerun_on_upstream: boolean;
  last_run_at: string | null;
  published_version_id: string | null;
  published_at: string | null;
  published_by: string | null;
}

export interface TransformInput {
  name?: string;
  kind: string;
  id?: string;
  mode?: string;
  where?: Record<string, unknown>;
  query?: Record<string, unknown>;
  limit?: number;
}

export interface TransformOperationSpec {
  kind: string;
  label: string;
  description: string;
}

export interface ProjectDataTableSummary {
  id: string;
  display_name: string;
  pg_table_name: string;
  columns: { name: string; type: string }[];
  row_count?: number;
}

export interface ProjectConnectorSummary {
  id: string;
  project_id: string;
  connector_type: string;
  display_name: string;
}

export interface TransformCreatePayload {
  project_id: string;
  display_name: string;
  description?: string | null;
  kind: string;
  operation_kind?: string;
  source_code?: string;
  inputs?: TransformInput[];
  schedule_cron?: string | null;
  auto_rerun_on_upstream?: boolean;
}

export async function fetchTransformOperationSpecs(
  signal?: AbortSignal,
): Promise<TransformOperationSpec[]> {
  return apiFetch<TransformOperationSpec[]>("/transforms/operation-kinds", {
    signal,
  });
}

export async function fetchProjectDataTables(
  projectId: string,
  optionsOrSignal?:
    | AbortSignal
    | {
        signal?: AbortSignal;
        q?: string;
        includeColumns?: boolean;
        limit?: number;
        offset?: number;
      },
): Promise<ProjectDataTableSummary[]> {
  const options =
    optionsOrSignal && "aborted" in optionsOrSignal
      ? { signal: optionsOrSignal }
      : (optionsOrSignal ?? {});
  const params = new URLSearchParams({
    project_id: projectId,
    limit: String(options.limit ?? 200),
  });
  if (options.offset !== undefined) params.set("offset", String(options.offset));
  if (options.q) params.set("q", options.q);
  if (options.includeColumns !== undefined) {
    params.set("include_columns", String(options.includeColumns));
  }
  return apiFetch<ProjectDataTableSummary[]>(
    `/tables?${params.toString()}`,
    { signal: options.signal },
  );
}

export async function fetchProjectConnectors(
  projectId: string,
  signal?: AbortSignal,
): Promise<ProjectConnectorSummary[]> {
  return apiFetch<ProjectConnectorSummary[]>(
    `/connectors?project_id=${encodeURIComponent(projectId)}`,
    { signal },
  );
}

export interface AssetVersionRead {
  id: string;
  asset_kind: string;
  asset_id: string;
  version_number: number;
  label: string | null;
  created_at: string;
}

export async function fetchProjectTransforms(
  projectId: string,
  options: {
    includeArchived?: boolean;
    includeSource?: boolean;
    limit?: number;
    offset?: number;
    signal?: AbortSignal;
  } = {},
): Promise<TransformSummary[]> {
  const params = new URLSearchParams();
  if (options.includeArchived) params.set("include_archived", "true");
  if (options.includeSource !== undefined) {
    params.set("include_source", String(options.includeSource));
  }
  if (options.limit !== undefined) params.set("limit", String(options.limit));
  if (options.offset !== undefined) params.set("offset", String(options.offset));
  const qs = params.toString();
  const path = `/projects/${projectId}/transforms${qs ? `?${qs}` : ""}`;
  return apiFetch<TransformSummary[]>(path, { signal: options.signal });
}

export async function fetchTransform(
  transformId: string,
  signal?: AbortSignal,
): Promise<TransformSummary> {
  return apiFetch<TransformSummary>(`/transforms/${transformId}`, { signal });
}

export interface TransformInputIssue {
  index: number;
  /** Stable code so the UI can branch on the issue category without
   *  parsing the human-readable message. Backend emits: missing,
   *  cross_project, duplicate, placeholder, invalid_kind, invalid_id,
   *  invalid_query, unsafe_table. */
  code: string;
  message: string;
}

export async function fetchTransformInputIssues(
  transformId: string,
  signal?: AbortSignal,
): Promise<TransformInputIssue[]> {
  return apiFetch<TransformInputIssue[]>(
    `/transforms/${transformId}/input-issues`,
    { signal },
  );
}

export interface TransformLineageAssetRef {
  kind: string;
  id: string;
  name: string;
}

export interface TransformExecutionVersionRef {
  id: string;
  version_number: number;
  label: string | null;
  created_at: string;
}

export interface TransformExecutionMaterializationRef {
  id: string;
  asset_kind: string;
  asset_id: string;
  emitted_at: string;
  row_count: number | null;
}

export interface TransformExecutionLineageRun {
  id: string;
  kind: string;
  outcome: "success" | "error";
  duration_ms: number;
  output_row_count: number | null;
  output_bytes: number | null;
  runner_exit_code: number | null;
  emitted_at: string;
  created_by: string | null;
  version: TransformExecutionVersionRef | null;
  materialization: TransformExecutionMaterializationRef | null;
}

export interface TransformExecutionLineageResponse {
  transform_id: string;
  transform_version: number;
  inputs: TransformLineageAssetRef[];
  output: TransformLineageAssetRef | null;
  runs: TransformExecutionLineageRun[];
}

export async function fetchTransformExecutionLineage(
  transformId: string,
  options: { limit?: number; signal?: AbortSignal } = {},
): Promise<TransformExecutionLineageResponse> {
  const params = new URLSearchParams();
  if (options.limit !== undefined) params.set("limit", String(options.limit));
  const qs = params.toString();
  return apiFetch<TransformExecutionLineageResponse>(
    `/transforms/${transformId}/execution-lineage${qs ? `?${qs}` : ""}`,
    { signal: options.signal },
  );
}

export type TransformApprovalStatus = "pending" | "approved" | "denied";

export interface TransformApprovalProposal {
  id: string;
  transform_id: string;
  version_id: string | null;
  version_number: number;
  status: TransformApprovalStatus;
  proposed_by: string | null;
  proposed_at: string;
  reason: string | null;
  decided_by: string | null;
  decided_at: string | null;
  decision_note: string | null;
  created_at: string;
  updated_at: string;
}

export async function fetchTransformApprovalProposals(
  transformId: string,
  options: {
    statusFilter?: TransformApprovalStatus;
    limit?: number;
    offset?: number;
    signal?: AbortSignal;
  } = {},
): Promise<TransformApprovalProposal[]> {
  const params = new URLSearchParams();
  if (options.statusFilter) params.set("status_filter", options.statusFilter);
  if (options.limit !== undefined) params.set("limit", String(options.limit));
  if (options.offset !== undefined)
    params.set("offset", String(options.offset));
  const qs = params.toString();
  return apiFetch<TransformApprovalProposal[]>(
    `/transforms/${transformId}/approval-proposals${qs ? `?${qs}` : ""}`,
    { signal: options.signal },
  );
}

export async function createTransformApprovalProposal(
  transformId: string,
  body: { versionId: string; reason?: string | null },
): Promise<TransformApprovalProposal> {
  return apiFetch<TransformApprovalProposal>(
    `/transforms/${transformId}/approval-proposals`,
    {
      method: "POST",
      body: JSON.stringify({
        version_id: body.versionId,
        reason: body.reason?.trim() || null,
      }),
    },
  );
}

export async function approveTransformApprovalProposal(
  transformId: string,
  proposalId: string,
  body: { note?: string | null } = {},
): Promise<TransformApprovalProposal> {
  return apiFetch<TransformApprovalProposal>(
    `/transforms/${transformId}/approval-proposals/${proposalId}/approve`,
    {
      method: "POST",
      body: JSON.stringify({ note: body.note?.trim() || null }),
    },
  );
}

export async function denyTransformApprovalProposal(
  transformId: string,
  proposalId: string,
  body: { note?: string | null } = {},
): Promise<TransformApprovalProposal> {
  return apiFetch<TransformApprovalProposal>(
    `/transforms/${transformId}/approval-proposals/${proposalId}/deny`,
    {
      method: "POST",
      body: JSON.stringify({ note: body.note?.trim() || null }),
    },
  );
}

export async function updateTransformSource(
  transformId: string,
  sourceCode: string,
  signal?: AbortSignal,
): Promise<TransformSummary> {
  return apiFetch<TransformSummary>(`/transforms/${transformId}`, {
    method: "PATCH",
    body: JSON.stringify({ source_code: sourceCode }),
    signal,
  });
}

export async function updateTransformInputs(
  transformId: string,
  inputs: TransformInput[],
  ifMatchVersion?: number,
  signal?: AbortSignal,
): Promise<TransformSummary> {
  const params =
    ifMatchVersion === undefined
      ? ""
      : `?${new URLSearchParams({ if_match_version: String(ifMatchVersion) })}`;
  return apiFetch<TransformSummary>(`/transforms/${transformId}${params}`, {
    method: "PATCH",
    body: JSON.stringify({ inputs }),
    signal,
  });
}

export async function createTransformRealtimeSession({
  transformId,
  mode,
}: {
  transformId: string;
  mode: RealtimeMode;
}): Promise<RealtimeSessionRead> {
  return createAssetRealtimeSession({
    assetKind: "transform",
    assetId: transformId,
    docKey: "source_code",
    mode,
  });
}

export async function checkpointRealtimeDocument(
  collabDocumentId: string,
  label?: string,
): Promise<AssetVersionRead> {
  const qs = label ? `?${new URLSearchParams({ label })}` : "";
  return apiFetch<AssetVersionRead>(
    `/realtime/documents/${collabDocumentId}/checkpoint${qs}`,
    { method: "POST" },
  );
}

// ── Template library ──────────────────────────────────────────────────────

export interface TransformTemplateSummary {
  id: string;
  title: string;
  description: string;
  category: string;
  kind: string;
  deprecated: boolean;
  default_input_count: number;
}

export interface TransformTemplateInputSlot {
  kind: string;
  id: string;
  name: string;
  /** Present on SQL template slots: the literal placeholder string
   *  inside the source_code that should be replaced with the
   *  bound DataTable's pg_table_name. */
  sql_placeholder?: string;
}

export interface TransformTemplateDetail extends TransformTemplateSummary {
  source_code: string;
  default_inputs: TransformTemplateInputSlot[];
}

export async function fetchTransformTemplateDetail(
  templateId: string,
  signal?: AbortSignal,
): Promise<TransformTemplateDetail> {
  return apiFetch<TransformTemplateDetail>(
    `/transform-templates/${templateId}`,
    { signal },
  );
}

export async function fetchTransformTemplates(
  options: { category?: string; kind?: string; signal?: AbortSignal } = {},
): Promise<TransformTemplateSummary[]> {
  const params = new URLSearchParams();
  if (options.category) params.set("category", options.category);
  if (options.kind) params.set("kind", options.kind);
  const qs = params.toString();
  return apiFetch<TransformTemplateSummary[]>(
    `/transform-templates${qs ? `?${qs}` : ""}`,
    { signal: options.signal },
  );
}

export async function instantiateTemplate(
  projectId: string,
  templateId: string,
  options: {
    /** slot name → DataTable id for SQL templates that need pg_table_name substitution */
    inputBindings?: Record<string, string>;
    /** The Library folder the new transform lands in. */
    folderId?: string;
    signal?: AbortSignal;
  } = {},
): Promise<TransformSummary> {
  const body =
    options.inputBindings && Object.keys(options.inputBindings).length > 0
      ? JSON.stringify(options.inputBindings)
      : undefined;
  return apiFetch<TransformSummary>(
    `/projects/${projectId}/transforms/from-template/${templateId}`,
    {
      method: "POST",
      headers: {
        ...(body ? { "Content-Type": "application/json" } : {}),
        ...libraryFolderHeaders(options.folderId),
      },
      body,
      signal: options.signal,
    },
  );
}

// ── Test harness ──────────────────────────────────────────────────────────

export interface TransformTestSummary {
  id: string;
  transform_id: string;
  name: string;
  description: string | null;
  last_outcome: "pass" | "fail" | "error" | null;
  last_run_at: string | null;
  fixture_input_count: number;
  expected_row_count: number;
}

export interface TransformTestRead extends TransformTestSummary {
  fixture_inputs: Record<string, Record<string, unknown>[]>;
  expected_output: Record<string, unknown>[];
  last_error: string | null;
  last_actual_output: Record<string, unknown>[] | null;
  created_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface TransformTestCreate {
  name: string;
  description?: string;
  fixture_inputs: Record<string, Record<string, unknown>[]>;
  expected_output: Record<string, unknown>[];
}

export async function fetchTransformTests(
  transformId: string,
  signal?: AbortSignal,
): Promise<TransformTestSummary[]> {
  return apiFetch<TransformTestSummary[]>(`/transforms/${transformId}/tests`, {
    signal,
  });
}

export async function fetchTransformTest(
  transformId: string,
  testId: string,
  signal?: AbortSignal,
): Promise<TransformTestRead> {
  return apiFetch<TransformTestRead>(
    `/transforms/${transformId}/tests/${testId}`,
    { signal },
  );
}

export async function createTransformTest(
  transformId: string,
  body: TransformTestCreate,
): Promise<TransformTestRead> {
  return apiFetch<TransformTestRead>(`/transforms/${transformId}/tests`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function deleteTransformTest(
  transformId: string,
  testId: string,
): Promise<void> {
  await apiFetch<void>(`/transforms/${transformId}/tests/${testId}`, {
    method: "DELETE",
  });
}

export async function runTransformTest(
  transformId: string,
  testId: string,
  signal?: AbortSignal,
): Promise<TransformTestRead> {
  return apiFetch<TransformTestRead>(
    `/transforms/${transformId}/tests/${testId}/run`,
    { method: "POST", signal },
  );
}

// ──────────────────────────────────────────────────────────────────────────

export interface RunTransformResult {
  transform_id: string;
  output_datatable_id: string;
  pg_table_name: string;
  row_count: number;
}

export async function runTransform(
  transformId: string,
  signal?: AbortSignal,
): Promise<RunTransformResult> {
  return apiFetch<RunTransformResult>(`/transforms/${transformId}/run`, {
    method: "POST",
    signal,
  });
}
