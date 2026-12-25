import { apiFetch } from "@/api/client";
import type { AggregateHow, ValueRef } from "./valueMenuRequest";

/** A column a breakdown record shows. */
export interface BreakdownField {
  name: string;
  label: string;
  value_type: "number" | "date" | "boolean" | "text";
}

export interface BreakdownGroup {
  /** Empty for the records with no value in the dimension. */
  key: string;
  /** The stored name (a status, a linked record, a category); null when the
   *  menu names it (a month, a year, yes or no, not set). */
  label: string | null;
  count: number;
  total: number | null;
  entity_id?: string | null;
}

export type BreakdownDimensionKind =
  | "type"
  | "state"
  | "related"
  | "category"
  | "boolean"
  | "month"
  | "year";

export interface BreakdownDimension {
  id: string;
  label: string;
  kind: BreakdownDimensionKind;
  groups: BreakdownGroup[];
}

export interface BreakdownRecord {
  id: string;
  kind: "entity" | "relationship";
  name: string | null;
  type_label: string;
  measure: number | null;
  /** The property this record's own menu opens on. */
  property: string | null;
  values: Record<string, unknown>;
}

export interface BreakdownMeasure {
  name: string;
  /** The record-table column (a field's ``name``) that holds it. */
  field: string;
  label: string;
  /** Sum over every readable contributor with a number. */
  total: number;
  counted: number;
  /** Readable contributors whose measure this viewer may not see. */
  withheld: number;
}

/** What a value-breakdown read answers, for the person viewing. */
export interface ValueBreakdown {
  contributors: { total: number; shown: number; hidden: number; deleted: number };
  types: BreakdownGroup[];
  reads: BreakdownField[];
  measure: BreakdownMeasure | null;
  filtered: number;
  filtered_total: number | null;
  dimensions: BreakdownDimension[];
  fields: BreakdownField[];
  records: { items: BreakdownRecord[]; total: number; offset: number; has_more: boolean };
}

/** One step of the drill path: a dimension and the group chosen in it. */
export interface BreakdownStep {
  dimension: string;
  key: string;
  /** How the step reads in the path: the group's name. */
  label: string;
}

export type BreakdownSort = "impact" | "name" | `field:${string}`;

export interface BreakdownQuery {
  path: readonly BreakdownStep[];
  search: string;
  sort: BreakdownSort;
  order: "asc" | "desc";
  offset: number;
  limit: number;
}

/** Each record once, with every property the value read from it, in the
 *  order the app read them. A value that read three properties of a
 *  thousand records sends a thousand entries. */
export interface CompactRef {
  entity_id?: string;
  relationship_id?: string;
  property_names: string[];
}

export function compactRefs(refs: readonly ValueRef[]): CompactRef[] {
  const byTarget = new Map<string, CompactRef>();
  for (const ref of refs) {
    const key = ref.relationshipId ? `r:${ref.relationshipId}` : `e:${ref.entityId}`;
    let entry = byTarget.get(key);
    if (!entry) {
      entry = ref.relationshipId
        ? { relationship_id: ref.relationshipId, property_names: [] }
        : { entity_id: ref.entityId as string, property_names: [] };
      byTarget.set(key, entry);
    }
    if (ref.property && !entry.property_names.includes(ref.property)) {
      entry.property_names.push(ref.property);
    }
  }
  return [...byTarget.values()];
}

export interface BreakdownBody {
  refs: CompactRef[];
  how?: AggregateHow;
  path: { dimension: string; key: string }[];
  search?: string;
  sort: BreakdownSort;
  order: "asc" | "desc";
  offset: number;
  limit: number;
}

/** The request body for one breakdown read. */
export function breakdownBody(
  refs: CompactRef[],
  how: AggregateHow | undefined,
  query: BreakdownQuery,
): BreakdownBody {
  const search = query.search.trim();
  return {
    refs,
    ...(how ? { how } : {}),
    path: query.path.map(({ dimension, key }) => ({ dimension, key })),
    ...(search ? { search } : {}),
    sort: query.sort,
    order: query.order,
    offset: query.offset,
    limit: query.limit,
  };
}

/** Reads one breakdown. The host menu reads as the signed-in person; a
 *  published app's menu reads with the viewer's own app credential. */
export type ReadBreakdown = (body: BreakdownBody, signal: AbortSignal) => Promise<ValueBreakdown>;

/** The signed-in read, for a value shown in ``projectId``. */
export function signedInBreakdownReader(projectId: string): ReadBreakdown {
  return (body, signal) =>
    apiFetch<ValueBreakdown>(
      `/ontology/value-breakdown?project_id=${encodeURIComponent(projectId)}`,
      { method: "POST", body: JSON.stringify(body), signal },
    );
}

/** The menu target for one breakdown record: the property the server says
 *  its own menu opens on (the measure, else the first one read). */
export function recordRef(record: BreakdownRecord): ValueRef {
  const target = record.kind === "relationship" ? { relationshipId: record.id } : { entityId: record.id };
  return record.property ? { ...target, property: record.property } : target;
}
