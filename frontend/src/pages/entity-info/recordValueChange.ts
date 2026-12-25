import { apiFetch } from "@/api/client";
import type { SourceWritebackOutcome } from "@/modules/tabular-ontology/sourceWriteback";

import { sourceWritebackOutcomes } from "./sourceWritebackFeedback";

/** A profile edit that replaces a value because the fact changed over time. */
export interface ValueChange {
  projectId: string;
  entityId: string;
  property: string;
  newValue: unknown;
  /** The day the new value began to hold (YYYY-MM-DD). */
  changedOn: string;
  /** The day the old value began to hold, when the person knows it. */
  previousSince: string | null;
}

/** Whether ``next`` replaces ``current`` with a different value, the way the
 *  server decides it (``write_plan._replaced_value``): a blank is filled, not
 *  replaced, and a string that differs only in case or spacing is the same
 *  value retyped. The server enforces the rule; this decides only whether the
 *  dialog asks. */
export function replacesValue(current: unknown, next: unknown): boolean {
  if (current === null || current === undefined || current === "") return false;
  if (Array.isArray(current) && current.length === 0) return false;
  if (next === null || next === undefined) return false;
  return comparable(current) !== comparable(next);
}

function comparable(value: unknown): string {
  if (typeof value === "string") return value.split(/\s+/).filter(Boolean).join(" ").toLowerCase();
  return JSON.stringify(value);
}

/**
 * Record that a fact changed over time instead of overwriting it. One server
 * operation makes the property time-varying on its type, keeps the old value
 * in the entity's history, and writes the new value dated from the change.
 * Answers what happened to the source cells the value was read from.
 */
export async function recordValueChange(
  change: ValueChange,
): Promise<SourceWritebackOutcome[]> {
  const response = await apiFetch<unknown>(
    `/ontology/entities/${change.entityId}/properties/${encodeURIComponent(change.property)}/changes`,
    {
      method: "POST",
      body: JSON.stringify({
        project_id: change.projectId,
        value: change.newValue,
        changed_on: `${change.changedOn}T00:00:00Z`,
        previous_since: change.previousSince ? `${change.previousSince}T00:00:00Z` : null,
        evidence: "Recorded as a change on the entity profile.",
      }),
    },
  );
  return sourceWritebackOutcomes(response);
}
