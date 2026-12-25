import { apiFetch } from "@/api/client";
import { defineSourceText } from "@/lib/i18n";

/** Where the object is, and how long it has been there. */
export type ObjectLifecycleState = {
  state: string;
  /** What every other badge in the product calls this state. */
  state_display_name: string;
  previous_state: string | null;
  previous_state_display_name: string | null;
  entered_at: string;
  dwell_seconds: number;
  updated_by_operation_run_id: string | null;
};

/**
 * One rule's relationship to this object right now.
 *
 * Disabled rules appear too. "A rule exists but is switched off" is the most
 * common answer to "why did nothing happen", so hiding them would send a
 * reader hunting for a rule that was in front of them the whole time.
 */
export type ObjectLifecycleWatch = {
  rule_id: string;
  name: string;
  trigger_kind: string;
  effect_kind: string;
  enabled: boolean;
  watching_now: boolean;
  fires_at: string | null;
  reason: string;
};

export type ObjectLifecycleTransition = {
  from_state: string | null;
  from_state_display_name: string | null;
  to_state: string;
  to_state_display_name: string;
  entered_at: string;
  actor_kind: string;
  actor_id: string | null;
  operation_run_id: string | null;
};

export type ObjectLifecycleRun = {
  id: string;
  status: string;
  operation_type_id: string;
  operation_display_name: string;
  created_at: string;
  proposed_by_kind: string | null;
};

export type ObjectLifecycleOperationEvent = {
  id: string;
  operation_run_id: string;
  operation_display_name: string;
  kind: string;
  payload: Record<string, unknown>;
  created_at: string;
};

export type ObjectLifecycle = {
  entity: { id: string; entity_type: string; canonical_name: string };
  /** Null when the object is not in a lifecycle at all. */
  now: ObjectLifecycleState | null;
  next: ObjectLifecycleWatch[];
  history: { transitions: ObjectLifecycleTransition[]; has_more: boolean };
  operation_history: {
    events: ObjectLifecycleOperationEvent[];
    has_more: boolean;
  };
  pending: ObjectLifecycleRun[];
};

export async function getObjectLifecycle(
  entityId: string,
  signal?: AbortSignal,
  historyLimit = 20,
): Promise<ObjectLifecycle> {
  const params = new URLSearchParams({ history_limit: String(historyLimit) });
  return apiFetch<ObjectLifecycle>(
    `/ontology/entities/${entityId}/lifecycle?${params.toString()}`,
    { signal },
  );
}

/** "6 hours", "3 days" -- how long, at the granularity a person reads. */
export function formatDuration(seconds: number): string {
  if (seconds < 60) return defineSourceText("under a minute");
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60)
    return defineSourceText(
      "{count, plural, one {# minute} other {# minutes}}",
      { count: minutes },
    );
  const hours = Math.floor(minutes / 60);
  if (hours < 48)
    return defineSourceText("{count, plural, one {# hour} other {# hours}}", {
      count: hours,
    });
  const days = Math.floor(hours / 24);
  return defineSourceText("{count, plural, one {# day} other {# days}}", {
    count: days,
  });
}

/** How far off a future instant is, or "now" once it has passed. */
export function formatUntil(iso: string, from: Date = new Date()): string {
  const seconds = Math.round((new Date(iso).getTime() - from.getTime()) / 1000);
  if (Number.isNaN(seconds)) return "";
  if (seconds <= 0) return defineSourceText("due now");
  return defineSourceText("in {duration}", {
    duration: formatDuration(seconds),
  });
}
