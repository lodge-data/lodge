import { apiFetch, hasApiStatus } from "@/api/client";
import type { ValueRef } from "../valueSource/valueMenuRequest";

/** Someone who acted. A published app's viewer is never told who: both are null. */
export interface HistoryPerson {
  id: string | null;
  name: string | null;
}

/** A mapping run that wrote the value, with the source version it read and
 *  what changed upstream of that version. */
export interface MappingRunCause {
  kind: "mapping_run";
  run_id: string;
  at: string | null;
  triggered_by: HistoryPerson | null;
  mapping: { id: string; name: string; version: number; edited_at: string | null } | null;
  source: {
    table_id: string;
    name: string;
    committed_at: string | null;
    row_count: number | null;
    previous_committed_at: string | null;
    same_version: boolean;
    first_read: boolean;
  } | null;
  edits: {
    id: string;
    name: string | null;
    version: number;
    edited_at: string | null;
    edited_by: HistoryPerson | null;
  }[];
  changed_inputs: { table_id: string; name: string | null; changed_at: string | null }[];
  /** Something upstream changed that this reader may not see. */
  withheld: boolean;
  cut_short: boolean;
}

export type HistoryCause =
  | MappingRunCause
  | { kind: "manual_edit"; by: HistoryPerson | null; replaced_a_value: boolean }
  | { kind: "operation"; run_id: string | null; name: string | null; by: HistoryPerson | null }
  | { kind: "dated_value"; by: HistoryPerson | null }
  | {
      kind: "merge";
      by: HistoryPerson | null;
      merged_record?: { id: string; name: string | null } | null;
      keeper_id?: string | null;
    }
  | {
      kind: "write";
      by: HistoryPerson | null;
      source: HistoryAsset | null;
      replaced: boolean;
    }
  | ({ kind: "asset" } & HistoryAsset)
  | { kind: "removed" | "restored"; by: HistoryPerson | null }
  | { kind: "unrecorded"; archived_reason?: string | null }
  | { kind: string; by?: HistoryPerson | null; name?: string | null };

export interface HistoryAsset {
  asset_kind: string;
  id: string | null;
  name: string | null;
}

export type HistoryEventKind =
  | "created"
  | "removed"
  | "restored"
  | "manual_edit"
  | "operation"
  | "dated"
  | "merge"
  | "state"
  | "written"
  | "source_change"
  | "source_row_added"
  | "source_row_removed";

/** One change of a value, newest first in a history. */
export interface HistoryEvent {
  at: string | null;
  kind: HistoryEventKind | string;
  value: unknown;
  value_known: boolean;
  previous_value: unknown;
  previous_known: boolean;
  cause: HistoryCause | null;
  source: { table_id: string; name: string; column: string } | null;
  note: string | null;
  valid_from?: string | null;
  valid_to?: string | null;
}

/** What ``GET .../history`` answers for one value. */
export interface ValueHistory {
  target: { kind: string; id: string; property: string | null; name: string | null };
  current: { value: unknown; known: boolean };
  events: HistoryEvent[];
  /** Source tables whose versions were read, and how far back. */
  sources: { name: string; older_versions_gone: boolean }[];
  next_cursor: string | null;
  /** Kinds of change with more records than one answer lists, and how many. */
  truncated: Record<string, number>;
  /** A source of this value is not shared with the reader. */
  withheld: boolean;
}

export interface HistoryRecord {
  id: string;
  name: string | null;
  /** Among the records the value counts now. */
  counted_now: boolean;
}

/** One change to a counted set: the records it added and removed, and why. */
export interface RecordSetBatch {
  key: string;
  at: string;
  entered_count: number;
  left_count: number;
  entered: HistoryRecord[];
  left: HistoryRecord[];
  count_before: number;
  count_after: number;
  cause: HistoryCause | null;
}

/** What ``POST .../value-history/records`` answers. */
export interface RecordSetHistory {
  types: string[];
  count_now: number;
  as_of: string;
  batches: RecordSetBatch[];
  next_cursor: string | null;
}

export interface RecordBatchPage {
  records: HistoryRecord[];
  total: number;
  next_offset: number | null;
}

export type BatchSide = "entered" | "left";

/**
 * The three history reads, with one credential. ``null`` means the value is
 * not shared with the reader (or no longer exists); any other failure throws.
 */
export interface HistoryReader {
  value(ref: ValueRef, cursor: string | null, signal: AbortSignal): Promise<ValueHistory | null>;
  records(
    entityIds: readonly string[],
    cursor: string | null,
    signal: AbortSignal,
  ): Promise<RecordSetHistory | null>;
  batch(
    entityIds: readonly string[],
    key: string,
    side: BatchSide,
    offset: number,
    asOf: string,
    signal: AbortSignal,
  ): Promise<RecordBatchPage | null>;
}

/** The query naming one value: its record or relationship, and property. */
export function historyQuery(ref: ValueRef, cursor: string | null): URLSearchParams {
  const query = new URLSearchParams();
  if (ref.property) query.set("property_name", ref.property);
  if (cursor) query.set("cursor", cursor);
  return query;
}

async function orHidden<T>(read: Promise<T>): Promise<T | null> {
  try {
    return await read;
  } catch (error) {
    // Lodge answers a value the reader may not read exactly as a missing
    // one, and a deleted record as gone.
    if (hasApiStatus(error, 404) || hasApiStatus(error, 410)) return null;
    throw error;
  }
}

/** Reuse the same governed read for the app and the tenant selected in Access control. */
export function readHistoryValue(ref: ValueRef, cursor: string | null, init: RequestInit) {
  const query = historyQuery(ref, cursor);
  const path = ref.relationshipId
    ? `/ontology/relationships/${encodeURIComponent(ref.relationshipId)}/history`
    : `/ontology/entities/${encodeURIComponent(ref.entityId as string)}/history`;
  return orHidden(apiFetch<ValueHistory>(query.size ? `${path}?${query}` : path, init));
}

/** Reads as the signed-in Lodge user, on the selected branch. */
export const lodgeHistoryReader: HistoryReader = {
  value(ref, cursor, signal) {
    return readHistoryValue(ref, cursor, { signal });
  },
  records(entityIds, cursor, signal) {
    return orHidden(
      apiFetch<RecordSetHistory>("/ontology/value-history/records", {
        method: "POST",
        body: JSON.stringify({ entity_ids: entityIds, cursor }),
        signal,
      }),
    );
  },
  batch(entityIds, key, side, offset, asOf, signal) {
    return orHidden(
      apiFetch<RecordBatchPage>("/ontology/value-history/records/batch", {
        method: "POST",
        body: JSON.stringify({ entity_ids: entityIds, key, side, offset, as_of: asOf }),
        signal,
      }),
    );
  },
};
