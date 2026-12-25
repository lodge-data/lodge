import type { LocalizedText } from "@/lib/i18n";
import { defineText, defineSourceText } from "@/lib/i18n";
import {
  isAgentOutputReview,
  type EditableSurface,
  type OperationRunSummary,
} from "@/modules/approvals/api";

/** The reviewer decisions an operation can declare. Kept in lockstep with the
 * backend ``ALLOWED_REVIEW_DECISIONS``. */
export type ReviewDecision = "approve" | "reject" | "request_revision";

const ALLOWED_DECISIONS: readonly ReviewDecision[] = [
  "approve",
  "reject",
  "request_revision",
];
const DEFAULT_DECISIONS: readonly ReviewDecision[] = ["approve", "reject"];

export const DECISION_LABELS: Record<ReviewDecision, LocalizedText> = {
  approve: defineText("Approve"),
  reject: defineText("Reject"),
  request_revision: defineText("Request revision"),
};

/** ``approve`` is the primary action; ``reject`` and ``request_revision`` are
 * secondary/outline so the primary decision reads clearly. */
export const DECISION_IS_PRIMARY: Record<ReviewDecision, boolean> = {
  approve: true,
  reject: false,
  request_revision: false,
};

/** The declared decisions for a run, deduped and filtered to the allowed set,
 * defaulting to approve/reject. Never empty. */
export function reviewDecisionsFor(run: OperationRunSummary): ReviewDecision[] {
  const raw = run.review_decisions;
  if (!Array.isArray(raw)) return [...DEFAULT_DECISIONS];
  const out: ReviewDecision[] = [];
  for (const value of raw) {
    const decision = value as ReviewDecision;
    if (ALLOWED_DECISIONS.includes(decision) && !out.includes(decision)) {
      out.push(decision);
    }
  }
  return out.length ? out : [...DEFAULT_DECISIONS];
}

export type ReviewFieldScope = "parameter" | "target_property";

/** One editable input on the review card, flattened from the server's editable
 * surface so the card renders parameters and target properties uniformly. */
export interface ReviewField {
  key: string;
  scope: ReviewFieldScope;
  name: string;
  label: string;
  readonly: boolean;
  original: unknown;
  schema?: Record<string, unknown>;
  /** The string shown in (and edited via) the input. */
  text: string;
  resolvedEntityName?: string | null;
}

/** ``due_date`` -> ``Due Date``: an identifier spaced for display. */
export function humanize(name: string): string {
  const words = name
    .split("_")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1));
  return words.join(" ") || name;
}

/** Render a stored value as editable text. Strings pass through; null/undefined
 * become empty; everything else is shown as JSON so structured values remain
 * visible and round-trippable. */
export function valueToText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}

/** Parse edited text back to a value, using the original's type as a hint:
 * a field that started as a string stays a string; otherwise we try JSON and
 * fall back to the raw string. */
export function textToValue(text: string, original: unknown): unknown {
  if (
    typeof original === "string" ||
    original === null ||
    original === undefined
  ) {
    return text;
  }
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

/** The flat list of editable fields for a run (parameters then target
 * properties), prefilled from the server's editable surface. */
export function reviewFields(run: OperationRunSummary): ReviewField[] {
  const surface: EditableSurface | null | undefined = run.editable_fields;
  if (!surface) return [];
  const fields: ReviewField[] = [];
  for (const param of surface.parameters ?? []) {
    fields.push({
      key: `parameter:${param.name}`,
      scope: "parameter",
      name: param.name,
      label: param.label || humanize(param.name),
      readonly: param.readonly,
      original: param.value,
      schema: param.schema_fragment,
      text: valueToText(param.value),
      resolvedEntityName: param.resolved_entity_name,
    });
  }
  for (const prop of surface.target_properties ?? []) {
    fields.push({
      key: `target_property:${prop.name}`,
      scope: "target_property",
      name: prop.name,
      label: humanize(prop.name),
      readonly: prop.readonly,
      original: prop.value,
      text: valueToText(prop.value),
    });
  }
  return fields;
}

/** One row of a draft's `recipients` list: a parish contact the single email
 * is addressed to. All three fields are always present (empty string when
 * unset) so parse -> edit -> serialize round-trips without dropping keys. */
export interface Recipient {
  name: string;
  email: string;
  role: string;
}

/** The one editable target property rendered as a structured recipient list
 * (add/remove rows) rather than a plain text input. */
export function isRecipientsField(field: ReviewField): boolean {
  return field.scope === "target_property" && field.name === "recipients";
}

function normalizeRecipient(entry: unknown): Recipient {
  const obj =
    entry && typeof entry === "object"
      ? (entry as Record<string, unknown>)
      : {};
  return {
    name: typeof obj.name === "string" ? obj.name : "",
    email: typeof obj.email === "string" ? obj.email : "",
    role: typeof obj.role === "string" ? obj.role : "",
  };
}

/** Parse a recipients field's stored/edited text (the server sends the list as
 * JSON text via {@link valueToText}) into rows. Anything unparseable or
 * non-array degrades to an empty list so the editor still offers "add". */
export function parseRecipients(text: string): Recipient[] {
  let raw: unknown;
  try {
    raw = text.trim() ? JSON.parse(text) : [];
  } catch {
    return [];
  }
  if (!Array.isArray(raw)) return [];
  return raw.map(normalizeRecipient);
}

/** Serialize rows back to the JSON text the review card diffs and submits. */
export function serializeRecipients(rows: Recipient[]): string {
  return JSON.stringify(rows);
}

export function addRecipient(rows: Recipient[]): Recipient[] {
  return [...rows, { name: "", email: "", role: "" }];
}

export function removeRecipientAt(
  rows: Recipient[],
  index: number,
): Recipient[] {
  return rows.filter((_, i) => i !== index);
}

export function updateRecipientAt(
  rows: Recipient[],
  index: number,
  patch: Partial<Recipient>,
): Recipient[] {
  return rows.map((row, i) => (i === index ? { ...row, ...patch } : row));
}

export interface ReviewEdits {
  parameters?: Record<string, unknown>;
  targetProperties?: Record<string, unknown>;
}

/** Diff the edited text values against each field's original, returning only
 * the changed, non-readonly fields split by scope. Readonly fields are never
 * included even if the map somehow carries a different value. */
export function computeEdits(
  fields: ReviewField[],
  values: Record<string, string>,
): ReviewEdits {
  const parameters: Record<string, unknown> = {};
  const targetProperties: Record<string, unknown> = {};
  for (const field of fields) {
    if (field.readonly) continue;
    const nextText = values[field.key] ?? field.text;
    if (nextText === valueToText(field.original)) continue;
    const nextValue = textToValue(nextText, field.original);
    if (field.scope === "parameter") parameters[field.name] = nextValue;
    else targetProperties[field.name] = nextValue;
  }
  const edits: ReviewEdits = {};
  if (Object.keys(parameters).length) edits.parameters = parameters;
  if (Object.keys(targetProperties).length)
    edits.targetProperties = targetProperties;
  return edits;
}

/** The endpoint calls the review card orchestrates. Injected so the logic is
 * unit-testable without the network. */
export interface ReviewApi {
  updateParameters: (
    runId: string,
    parameters: Record<string, unknown>,
  ) => Promise<unknown>;
  updateTargetProperties: (
    runId: string,
    properties: Record<string, unknown>,
  ) => Promise<unknown>;
  approve: (runId: string, expectedVersion?: string | null) => Promise<unknown>;
  execute: (runId: string) => Promise<unknown>;
  reject: (runId: string) => Promise<unknown>;
  requestRevision: (runId: string) => Promise<unknown>;
}

/** Drive one reviewer decision. Approve persists any edits (parameters then
 * target properties) then approves and runs the operation; for an agent's
 * held output the approval itself writes the values, so there is no execute.
 * Request-revision and reject discard edits and call their single
 * transition. */
export async function submitReviewDecision({
  run,
  decision,
  edits,
  api,
  onApproved,
}: {
  run: OperationRunSummary;
  decision: ReviewDecision;
  edits: ReviewEdits;
  api: ReviewApi;
  onApproved?: () => void | Promise<void>;
}): Promise<void> {
  if (decision === "approve") {
    // Approve the values as they stand after this reviewer's own edits: each
    // edit answers with the run's new review_version. Anyone else's change in
    // between still fails the approval with 409.
    let version = run.review_version ?? null;
    if (edits.parameters) {
      version =
        reviewVersionOf(await api.updateParameters(run.id, edits.parameters)) ??
        version;
    }
    if (edits.targetProperties) {
      version =
        reviewVersionOf(
          await api.updateTargetProperties(run.id, edits.targetProperties),
        ) ?? version;
    }
    await api.approve(run.id, version);
    if (!isAgentOutputReview(run)) await api.execute(run.id);
    await onApproved?.();
    return;
  }
  if (decision === "request_revision") {
    await api.requestRevision(run.id);
    return;
  }
  await api.reject(run.id);
}

function reviewVersionOf(updated: unknown): string | null {
  const version =
    updated && typeof updated === "object"
      ? (updated as { review_version?: unknown }).review_version
      : null;
  return typeof version === "string" ? version : null;
}

/** Who decided the run, and when, for run history: the reviewer of the
 * agent's output when there was one (approved or rejected), otherwise whoever
 * approved it to run. Null when nobody did (auto-approved, or still pending). */
export function runDecision(
  run: OperationRunSummary,
): { name: string; at: string | null } | null {
  if (run.output_reviewed_by_display_name) {
    return {
      name: run.output_reviewed_by_display_name,
      at: run.output_reviewed_at ?? null,
    };
  }
  if (run.approved_by_display_name) {
    return { name: run.approved_by_display_name, at: run.approved_at ?? null };
  }
  return null;
}

/** Who to name for a run in its history: whoever decided it, otherwise
 * whoever ran it (a run that executed without review), otherwise whoever
 * proposed it. Null when the run names nobody the caller may see. */
export function runPersonName(run: OperationRunSummary): string | null {
  return (
    runDecision(run)?.name ??
    run.executed_by_display_name ??
    run.proposed_by_display_name ??
    null
  );
}

/** The parameters the run's agent reported, for an agent output review. Empty
 * when the run is not one, or when its result is withheld from the caller. */
export function reportedParameterNames(run: OperationRunSummary): Set<string> {
  if (!isAgentOutputReview(run)) return new Set();
  const reported = run.result?.reported_parameters;
  return new Set(
    Array.isArray(reported)
      ? reported.filter((name): name is string => typeof name === "string")
      : [],
  );
}

export function operationLabel(run: OperationRunSummary): string {
  return (
    run.operation_display_name ??
    run.operation_name ??
    defineSourceText("Operation")
  );
}

export function targetLabel(run: OperationRunSummary): string {
  return run.target_entity_name ?? run.target_entity_id;
}

export function confirmCopy(
  decision: ReviewDecision,
  run: OperationRunSummary,
): {
  title: LocalizedText;
  description: LocalizedText;
  confirmLabel: LocalizedText;
  destructive: boolean;
} {
  const operation = operationLabel(run);
  const target = targetLabel(run);
  if (decision === "approve" && isAgentOutputReview(run)) {
    return {
      title: defineText("Approve the agent's result?"),
      description: defineText(
        'The values the agent reported for "{value0}" on "{value1}" will be written, with your edits.',
        { value0: operation, value1: target },
      ),
      confirmLabel: defineText("Approve & apply"),
      destructive: false,
    };
  }
  if (decision === "reject" && isAgentOutputReview(run)) {
    return {
      title: defineText("Reject the agent's result?"),
      description: defineText(
        'Nothing the agent reported for "{value0}" on "{value1}" will be written.',
        { value0: operation, value1: target },
      ),
      confirmLabel: defineText("Reject"),
      destructive: true,
    };
  }
  if (decision === "approve") {
    return {
      title: defineText("Approve and run this operation?"),
      description: defineText(
        '"{value0}" on "{value1}" will run with your edits.',
        { value0: operation, value1: target },
      ),
      confirmLabel: defineText("Approve & run"),
      destructive: false,
    };
  }
  if (decision === "request_revision") {
    return {
      title: defineText("Send back for revision?"),
      description: defineText(
        '"{value0}" on "{value1}" will move to its revision state and be re-proposed after changes.',
        { value0: operation, value1: target },
      ),
      confirmLabel: defineText("Request revision"),
      destructive: false,
    };
  }
  return {
    title: defineText("Reject this operation?"),
    description: defineText('"{value0}" on "{value1}" will not run.', {
      value0: operation,
      value1: target,
    }),
    confirmLabel: defineText("Reject"),
    destructive: true,
  };
}
