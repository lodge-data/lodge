import { apiFetch, ApiRequestError } from "@/api/client";
import type { OperationEffectSchema } from "@/modules/admin/entityTypes/types";

/** One reviewer-editable parameter of a pending run. ``schema_fragment`` is
 * the JSON-schema property definition so the panel can pick an input type. */
export interface EditableParameterField {
  name: string;
  label: string;
  readonly: boolean;
  value: unknown;
  schema_fragment: Record<string, unknown>;
  resolved_entity_name?: string | null;
}

/** One reviewer-editable target-entity property (an effect ``target_property``
 * reference the operation reads). */
export interface EditableTargetProperty {
  name: string;
  readonly: boolean;
  value: unknown;
}

/** The fields a reviewer may edit on a pending run before deciding:
 * non-readonly parameters UNION the effect-referenced target properties. */
export interface EditableSurface {
  parameters: EditableParameterField[];
  target_properties: EditableTargetProperty[];
}

/** One governed operation run, as returned by
 * ``GET /ontology/operation-runs``. The ``*_name`` fields are the
 * server-joined display context so approvers see names, not ids;
 * ``review_decisions`` + ``editable_fields`` drive the shared review card. */
export interface OperationRunSummary {
  id: string;
  project_id: string;
  tenant_id?: string | null;
  operation_type_id: string;
  target_entity_id: string;
  status: string;
  parameters: Record<string, unknown>;
  result?: Record<string, unknown>;
  result_withheld?: boolean;
  source_refs?: Array<Record<string, unknown>>;
  error: string | null;
  cancel_requested_at?: string | null;
  progress_status?: string | null;
  progress_stage?: string | null;
  progress_detail?: string | null;
  progress_stages_completed?: number;
  proposed_by: string | null;
  proposed_by_kind: string;
  /** Who approved the run to go ahead, and when. */
  approved_by?: string | null;
  approved_at?: string | null;
  executed_at?: string | null;
  /** Who approved or rejected an agent's reported output, for an operation
   * that holds it for review (``pending_output_review``). */
  output_reviewed_by?: string | null;
  output_reviewed_at?: string | null;
  project_branch_id: string | null;
  managed_pipeline_run_id?: string | null;
  created_at: string;
  operation_name: string | null;
  operation_display_name: string | null;
  execution_adapter?: string | null;
  target_entity_name: string | null;
  proposed_by_display_name: string | null;
  approved_by_display_name?: string | null;
  /** Who ran the run (stamped when it starts executing). */
  executed_by?: string | null;
  executed_by_display_name?: string | null;
  /** Opaque version of the values as this caller read them. Approving an
   * agent's held output must send it back; null when the values are withheld. */
  review_version?: string | null;
  /** True when parameter values are withheld from this caller. */
  parameters_withheld?: boolean;
  /** True when the governing decision contains protected state or values. */
  policy_decision_withheld?: boolean;
  output_reviewed_by_display_name?: string | null;
  parameter_schema?: Record<string, unknown>;
  effect_schema?: OperationEffectSchema;
  review_decisions?: string[];
  /** False when the caller may not decide this run: the operation's approver
   * roles exclude them, or they proposed it and self-approval is off. */
  can_approve?: boolean | null;
  editable_fields?: EditableSurface | null;
  /** File deliverables the proposing pipeline run produced (e.g. the drafted
   * support document), so the reviewer can read what they are approving. */
  run_deliverables?: Array<{
    file_id: string;
    filename: string;
    content_type: string;
    size_bytes: number;
  }>;
}

export type OperationRunBulkReviewAction = "approve_execute" | "cancel";

/** The statuses a reviewer decides: a proposal waiting to run, and an agent's
 * reported output waiting to be written. Kept in lockstep with the backend
 * ``REVIEW_PENDING_RUN_STATUSES``. */
export const REVIEW_PENDING_STATUSES = [
  "pending_approval",
  "pending_output_review",
] as const;

export function isAwaitingReview(status: string): boolean {
  return (REVIEW_PENDING_STATUSES as readonly string[]).includes(status);
}

/** Non-terminal run statuses: outstanding work on the target. Kept in
 * lockstep with the backend ``OPEN_RUN_STATUSES``. */
const OPEN_RUN_STATUSES: readonly string[] = [
  "draft",
  "approved",
  "executing",
  ...REVIEW_PENDING_STATUSES,
];

export function isOpenRun(status: string): boolean {
  return OPEN_RUN_STATUSES.includes(status);
}

/** A run holding the values its agent reported, not yet written. */
export function isAgentOutputReview(
  run: Pick<OperationRunSummary, "status">,
): boolean {
  return run.status === "pending_output_review";
}

export interface OperationRunBulkReviewResult {
  run_id: string;
  ok: boolean;
  status: string | null;
  error: string | null;
  run: OperationRunSummary | null;
}

export interface OperationRunBulkReviewResponse {
  action: OperationRunBulkReviewAction;
  total: number;
  succeeded: number;
  failed: number;
  results: OperationRunBulkReviewResult[];
}

export async function listPendingOperationRuns(
  projectId: string,
  opts: { signal?: AbortSignal } = {},
): Promise<OperationRunSummary[]> {
  return apiFetch<OperationRunSummary[]>(
    `/ontology/operation-runs?project_id=${projectId}&status=${REVIEW_PENDING_STATUSES.join(",")}&limit=500`,
    { signal: opts.signal },
  );
}

/** Message to surface for a failed approvals action: the API error's own
 * message when it has one, the caller's fallback otherwise. Shared by every
 * approvals surface so error handling cannot drift between them. */
export function approvalErrorMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiRequestError) return e.message || fallback;
  if (e instanceof Error) return e.message || fallback;
  return fallback;
}

/** Cheap count of runs waiting on a reviewer for the project, backing the
 * Approvals-tab badge. Matches ``listPendingOperationRuns``' scope: live
 * approvals plus checked-out branch approvals that still need review. */
export async function getPendingApprovalCount(
  projectId: string,
  opts: { signal?: AbortSignal } = {},
): Promise<number> {
  const res = await apiFetch<{ count: number }>(
    `/ontology/operation-runs/pending-count?project_id=${projectId}`,
    { signal: opts.signal },
  );
  return res.count;
}

/** Governed operation runs a managed-pipeline run (or run node) produced,
 * including test-scoped rows for that specific run. Scoped to a single run the
 * operator is already viewing in the automation run panel; key by the propose
 * node's run-node id (or the pipeline run id). */
export async function listRunOperationRuns(
  projectId: string,
  keys: { runId?: string; runNodeId?: string },
): Promise<OperationRunSummary[]> {
  const params = new URLSearchParams({ project_id: projectId });
  if (keys.runId) params.set("managed_pipeline_run_id", keys.runId);
  if (keys.runNodeId)
    params.set("managed_pipeline_run_node_id", keys.runNodeId);
  return apiFetch<OperationRunSummary[]>(
    `/ontology/operation-runs/for-pipeline-run?${params.toString()}`,
  );
}

export async function executeOperationRun(
  runId: string,
): Promise<OperationRunSummary> {
  return apiFetch<OperationRunSummary>(
    `/ontology/operation-runs/${runId}/execute`,
    { method: "POST" },
  );
}

/** Approve a pending run. ``expectedVersion`` is the ``review_version`` the
 * reviewer read; required for an agent's held output, and a changed run
 * answers 409 instead of applying values nobody reviewed. */
export async function approveOperationRun(
  runId: string,
  expectedVersion?: string | null,
): Promise<OperationRunSummary> {
  return apiFetch<OperationRunSummary>(
    `/ontology/operation-runs/${runId}/approve`,
    expectedVersion
      ? {
          method: "POST",
          body: JSON.stringify({ expected_version: expectedVersion }),
        }
      : { method: "POST" },
  );
}

export async function cancelOperationRun(
  runId: string,
): Promise<OperationRunSummary> {
  return apiFetch<OperationRunSummary>(
    `/ontology/operation-runs/${runId}/cancel`,
    { method: "POST" },
  );
}

export async function bulkReviewOperationRuns(
  projectId: string,
  runIds: string[],
  action: OperationRunBulkReviewAction,
  expectedVersions: Record<string, string> = {},
): Promise<OperationRunBulkReviewResponse> {
  return apiFetch<OperationRunBulkReviewResponse>(
    "/ontology/operation-runs/bulk-review",
    {
      method: "POST",
      body: JSON.stringify({
        project_id: projectId,
        run_ids: runIds,
        action,
        expected_versions: expectedVersions,
      }),
    },
  );
}

/** Persist edits to a pending run's parameters before deciding. Readonly
 * parameters are rejected server-side. */
export async function updateOperationRunParameters(
  runId: string,
  parameters: Record<string, unknown>,
): Promise<OperationRunSummary> {
  return apiFetch<OperationRunSummary>(
    `/ontology/operation-runs/${runId}/parameters`,
    { method: "PATCH", body: JSON.stringify({ parameters }) },
  );
}

/** Persist edits to the target entity's properties the operation reads. Only
 * effect-referenced, non-readonly properties are accepted server-side. */
export async function updateOperationRunTargetProperties(
  runId: string,
  properties: Record<string, unknown>,
): Promise<OperationRunSummary> {
  return apiFetch<OperationRunSummary>(
    `/ontology/operation-runs/${runId}/target-properties`,
    { method: "PATCH", body: JSON.stringify({ properties }) },
  );
}

/** Exactly what an email send operation would deliver, resolved without
 * sending: the From identity, the full resolved recipient list, subject, and
 * body. Backed by ``GET /ontology/operation-runs/{id}/email-preview``. */
export interface EmailSendPreview {
  provider: string;
  from_address: string | null;
  to: string[];
  subject: string | null;
  body: string | null;
  recipient_error: string | null;
}

/** Fetch the pre-send preview for an email operation run. Read-only (runs the
 * adapter in simulate scope). Null when the run's operation sends no email:
 * the server answers 204, so asking for every pending run is not an error. */
export async function fetchEmailSendPreview(
  runId: string,
): Promise<EmailSendPreview | null> {
  const preview = await apiFetch<EmailSendPreview | undefined>(
    `/ontology/operation-runs/${runId}/email-preview`,
  );
  return preview ?? null;
}

/** One hop in the decision-provenance chain: an upstream step and what it
 * decided, with a count of the evidence it produced. */
export interface ProvenanceStep {
  node_key: string;
  label: string;
  decision: string;
  kind: string;
  status: string;
  evidence_count: number;
}

/** The chain of logic that led to a proposed action. ``depth`` is the number
 * of upstream hops before the proposing step (0 = a one-shot flag). */
export interface OperationProvenance {
  origin: string;
  summary: string;
  steps: ProvenanceStep[];
  depth: number;
}

/** Fetch the decision-provenance chain for a proposed operation. Read-only. */
export async function fetchOperationProvenance(
  runId: string,
): Promise<OperationProvenance> {
  return apiFetch<OperationProvenance>(
    `/ontology/operation-runs/${runId}/provenance`,
  );
}

/** Send the target back for revision (state move + terminate the run). Only
 * allowed when the operation declares ``request_revision``. */
export async function requestOperationRunRevision(
  runId: string,
): Promise<OperationRunSummary> {
  return apiFetch<OperationRunSummary>(
    `/ontology/operation-runs/${runId}/request-revision`,
    { method: "POST" },
  );
}
