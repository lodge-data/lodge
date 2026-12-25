/**
 * The records and options of the operations module (see operations.ts), kept
 * apart from its validation and transport code. Types only.
 */

export interface OperationTypeRecord {
  id: string;
  name: string;
  status: string;
  [key: string]: unknown;
}

/** What happened to one source cell a run's (or an edit's) value came from.
 *
 * Lodge writes an edit of a value read from a connected source (a Google
 * Sheet row, a CRM record) back to that source. `written`: the source now
 * holds the value. `overwritten`: the source had changed, the mapping lets
 * Lodge edits win, and the source's newer value is kept in the property's
 * history. `unchanged`: the source already held it. `not_written`: kept in
 * Lodge only, `message` says why, and it is listed for a retry. A refused edit
 * (`conflict_refused` or `refused`) fails the run instead, with `error`
 * naming both values. */
export interface SourceWritebackOutcome {
  property: string;
  mapping_id: string;
  mapping_name: string;
  status:
    | "written"
    | "overwritten"
    | "unchanged"
    | "not_written"
    | "refused"
    | "conflict_refused";
  message: string | null;
  /** Plain words for each cell, such as "Site Log / Repairs, cell F12". */
  locations: string[];
  lodge_value: unknown;
  /** The value as written to the source, after the mapping's value map. */
  source_value: unknown;
  read_value: unknown;
  /** The source's own value when it had changed since Lodge read it. */
  source_current_values: string[];
  writeback_id: string | null;
}

/** A value a run carried that did not become the record's value. It was not
 * sent to the source either, so Lodge and the source still agree. */
export interface NotAppliedValue {
  entity_id: string;
  property: string;
  value: unknown;
  /** `hand_edit`: a person edited the property by hand, and only a later
   * decision by a person replaces that. `not_current`: the value was added to
   * the property's history with its own date, and another one holds now. */
  reason: "hand_edit" | "not_current";
  /** The reason in plain words. */
  message: string;
}

/** A person's earlier hand edit that a later decision by a person replaced. */
export interface ReplacedHandEdit {
  entity_id: string;
  property: string;
  edited_by: string | null;
  edited_at: string | null;
  /** Present for the run's own target record. */
  previous_value?: unknown;
}

export interface OperationRunRecord {
  id: string;
  /** `draft`, `pending_approval`, `approved`, `executing`,
   * `pending_output_review`, `succeeded`, `failed` or `cancelled`. A run in
   * `pending_output_review` holds the values its agent reported, in
   * `parameters`, until a reviewer in Lodge approves (writes them) or rejects
   * them. App code cannot decide or edit it. */
  status: string;
  /** True when the result is withheld because its inputs are unavailable. */
  result_withheld?: boolean;
  /** Opaque version of the values as the viewer read them; pass it as
   * `approveOperationRun(id, { expectedVersion })`. */
  review_version?: string | null;
  /** False when the viewing user may not decide this pending run: the
   * operation type limits approvers (`approver_roles`) or bars the proposer
   * (`allow_self_approval: false`), or for agent output the user who launched
   * the agent. Present on `listOperationRuns` results. */
  can_approve?: boolean | null;
  proposed_by_display_name?: string | null;
  /** Who approved the run to go ahead. */
  approved_by_display_name?: string | null;
  /** Who ran it: the signed-in person whose request executed the run. A caller
   * allowed to approve runs sees an email when the person has no name. */
  executed_by_display_name?: string | null;
  /** Who approved or rejected the agent's reported output. */
  output_reviewed_by_display_name?: string | null;
  /** What the run did. `result.source_writeback` lists what happened to each
   * source cell the run's edits were written back to. `result.not_applied`
   * lists the values the record did not take: a run can succeed without
   * changing a field a person edited by hand. */
  result?: {
    source_writeback?: SourceWritebackOutcome[];
    not_applied?: NotAppliedValue[];
    replaced_hand_edits?: ReplacedHandEdit[];
    [key: string]: unknown;
  } | null;
  /** Why a `failed` run failed, such as an edit its source refused because the
   * source changed after Lodge read it (both values are named). */
  error?: string | null;
  [key: string]: unknown;
}

/** The source write-back outcomes a run reports; empty when it wrote none. */
export function sourceWritebackOf(run: OperationRunRecord): SourceWritebackOutcome[] {
  const outcomes = run.result?.source_writeback;
  return Array.isArray(outcomes) ? outcomes : [];
}

/** The values a run carried that its records did not take; empty when all of
 * them were applied. */
export function notAppliedOf(run: OperationRunRecord): NotAppliedValue[] {
  const values = run.result?.not_applied;
  return Array.isArray(values) ? values : [];
}

export interface ListOperationTypesOptions {
  /** Restrict to types that apply to one entity type. */
  targetEntityType?: string;
  includeArchived?: boolean;
}

/**
 * Who presents the approval decision for a run that needs one.
 *
 * `"host"` (the default) lets App Workspace open Lodge's approvals dialog
 * over the app. `"app"` means the app shows its own decision UI and calls
 * `approveOperationRun` / `rejectOperationRun` itself. Outside App Workspace
 * there is no host dialog, so the value changes nothing.
 */
export type OperationApprovalPresenter = "host" | "app";

export interface ApplyOperationOptions {
  targetEntityId: string;
  parameters?: Record<string, unknown>;
  approval?: OperationApprovalPresenter;
  /** Makes the call safe to retry: 1-200 characters, unique per intended run
   * (a UUID is a good choice). Sent as `Idempotency-Key`. Calling again with
   * the same key and the same operation, target and parameters returns the
   * run the first call created, in its current status, without executing it
   * again. The same key with anything different is refused with a 409. Reuse
   * a key only to retry, and give a new run a new key. */
  idempotencyKey?: string;
}

export interface ListOperationRunsOptions {
  /** One status or several, e.g. `"pending_approval"` or
   * `["pending_approval", "pending_output_review"]` for every run waiting on
   * a reviewer. */
  status?: string | string[];
  targetEntityId?: string;
  /** 1-500; the server default is 100. */
  limit?: number;
}

export interface ApproveOperationRunOptions {
  /** Execute the run once approved. Defaults to true. */
  execute?: boolean;
  /** The run's `review_version` as the viewer read it (from
   * `listOperationRuns`). When given, the server refuses with 409 if the run
   * changed since, so what is approved is what was shown. */
  expectedVersion?: string;
}

export interface OperationEventRecord {
  id: string;
  kind: string;
  actor_user_id: string | null;
  /** The actor's display name: null for a system event, or for someone not in
   * the run's tenant, a platform account, or the project's owners and members.
   * A caller allowed to approve runs sees an email when the actor has no name. */
  actor_display_name?: string | null;
  payload: Record<string, unknown>;
  created_at: string;
  [key: string]: unknown;
}

export interface CreateEntityInput {
  entityType: string;
  name: string;
  properties?: Record<string, unknown>;
  evidenceFileIds?: string[];
}
