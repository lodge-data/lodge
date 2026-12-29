import type {
  WritebackField,
  WritebackReview,
  WritebackSource,
  WritebackTarget,
} from "./types";

/** How a field reads in the review, one per row. */
export type FieldState =
  | "writes"
  /** Only an edit permission, a reconnect or a column to pick is missing.
   * Edits are saved in Lodge and reach the source once that is done. */
  | "queued"
  /** Needs settings reviewed; edits are refused until then. */
  | "fix"
  /** Never editable in Lodge; the note says why. */
  | "read_only";

export function fieldState(field: WritebackField): FieldState {
  if (field.status !== "blocked") return field.status;
  return field.queued ? "queued" : "fix";
}

/** Fields whose edits do not reach this source yet. */
export function isBlocked(field: WritebackField): boolean {
  return field.status === "blocked";
}

/** A source Lodge can still see, as opposed to one whose table is gone. */
export function isVisible(source: WritebackSource): boolean {
  return source.kind !== "";
}

/** "<tab> › <column>", where one edit lands in its source. */
export function targetText(target: WritebackTarget): string {
  return `${target.place} › ${target.column_label}`;
}

/** The login one step changes, the sources it reaches, and their fields. */
export interface AccountStep {
  accountId: string;
  action: string | null;
  sources: WritebackSource[];
  fieldKeys: Set<string>;
}

/** A field that needs a choice only a person can make, in one source. */
export interface FieldStep {
  source: WritebackSource;
  field: WritebackField;
}

export interface ReviewSteps {
  allow: AccountStep[];
  reconnect: AccountStep[];
  fields: FieldStep[];
  count: number;
}

function addAccount(
  steps: Map<string, AccountStep>,
  key: string,
  accountId: string,
  action: string | null,
  source: WritebackSource,
  field: WritebackField,
) {
  const step = steps.get(key) ?? {
    accountId,
    action,
    sources: [],
    fieldKeys: new Set<string>(),
  };
  if (!step.sources.some((item) => item.key === source.key))
    step.sources.push(source);
  step.fieldKeys.add(field.key);
  steps.set(key, step);
}

/**
 * The fewest actions that fix every blocked field. Permission and reconnect
 * are one step per login and permission, however many fields wait on it.
 * Only a field needing a person's choice is its own step.
 */
export function reviewSteps(review: WritebackReview): ReviewSteps {
  const allow = new Map<string, AccountStep>();
  const reconnect = new Map<string, AccountStep>();
  const fields: FieldStep[] = [];
  for (const source of review.sources) {
    for (const field of source.fields) {
      let needsChoice = false;
      for (const problem of field.problems) {
        if (problem.fix === "allow_edits" && problem.account_id) {
          const action = problem.action ?? null;
          addAccount(
            allow,
            `${problem.account_id}:${action}`,
            problem.account_id,
            action,
            source,
            field,
          );
        } else if (problem.fix === "reconnect" && problem.account_id) {
          addAccount(
            reconnect,
            problem.account_id,
            problem.account_id,
            null,
            source,
            field,
          );
        } else needsChoice = true;
      }
      if (needsChoice) fields.push({ source, field });
    }
  }
  return {
    allow: [...allow.values()],
    reconnect: [...reconnect.values()],
    fields,
    count: allow.size + reconnect.size + fields.length,
  };
}

export interface ReviewSummary {
  /** Distinct fields this app edits that write back, now or once fixed. */
  fields: number;
  /** Distinct fields whose edits do not reach a source yet. */
  blockedFields: number;
  /** Of those, fields whose edits are refused until fixed (not queued). */
  refusedFields: number;
  /** Distinct fields that can never be edited in Lodge. */
  readOnlyFields: number;
  /** The sources the review names: every row of its source list. */
  sources: number;
  /** Sources at least one blocked field comes from. */
  blockedSources: number;
  /** Every blocked source is a spreadsheet. */
  spreadsheets: boolean;
}

/** Every count the review shows, from one pass, so the header, the diagram
 * and the list can never disagree. */
export function summarize(review: WritebackReview): ReviewSummary {
  const writable = new Set<string>();
  const blocked = new Set<string>();
  const refused = new Set<string>();
  const readOnly = new Set<string>();
  let blockedSources = 0;
  let spreadsheets = true;
  for (const source of review.sources) {
    for (const field of source.fields) {
      if (field.status === "read_only") readOnly.add(field.key);
      else writable.add(field.key);
      if (isBlocked(field)) blocked.add(field.key);
      if (fieldState(field) === "fix") refused.add(field.key);
    }
    if (source.fields.some(isBlocked)) {
      blockedSources += 1;
      spreadsheets &&= source.kind === "google_drive";
    }
  }
  // A field writing to one source and read-only in another is read-only.
  for (const key of readOnly) {
    writable.delete(key);
    blocked.delete(key);
    refused.delete(key);
  }
  return {
    fields: writable.size,
    blockedFields: blocked.size,
    refusedFields: refused.size,
    readOnlyFields: readOnly.size,
    sources: review.sources.length,
    blockedSources,
    spreadsheets: blockedSources > 0 && spreadsheets,
  };
}

const ORDER: Record<FieldState, number> = {
  fix: 0,
  queued: 1,
  writes: 2,
  read_only: 3,
};

/** Fields needing a person first, then the rest. */
export function sortedFields(source: WritebackSource): WritebackField[] {
  return [...source.fields].sort(
    (left, right) =>
      ORDER[fieldState(left)] - ORDER[fieldState(right)] ||
      left.label.localeCompare(right.label),
  );
}

/** Sources with something to fix first; a source Lodge can't see, last. */
export function sortedSources(review: WritebackReview): WritebackSource[] {
  const rank = (source: WritebackSource) =>
    !isVisible(source)
      ? 3
      : source.fields.some(isBlocked)
        ? 0
        : source.fields.some((f) => f.status === "writes")
          ? 1
          : 2;
  return [...review.sources].sort(
    (left, right) =>
      rank(left) - rank(right) || left.name.localeCompare(right.name),
  );
}

/** One sheet tab (or table) of a source and the fields written to it. A field
 * written to several tabs sits under each; a field with no target, under `null`. */
export interface PlaceGroup {
  place: string | null;
  fields: WritebackField[];
}

export function fieldsByPlace(source: WritebackSource): PlaceGroup[] {
  const groups = new Map<string | null, WritebackField[]>();
  for (const field of sortedFields(source)) {
    const places = [...new Set(field.targets.map((target) => target.place))];
    for (const place of places.length ? places : [null]) {
      const group = groups.get(place) ?? [];
      group.push(field);
      groups.set(place, group);
    }
  }
  const rank = (group: PlaceGroup) =>
    group.place === null ? 2 : group.fields.some(isBlocked) ? 0 : 1;
  return [...groups.entries()]
    .map(([place, fields]) => ({ place, fields }))
    .sort(
      (left, right) =>
        rank(left) - rank(right) ||
        (left.place ?? "").localeCompare(right.place ?? ""),
    );
}

function normalize(value: string): string {
  return value.replaceAll("_", " ").toLocaleLowerCase();
}

/** Every field matching a search, with the source it comes from. */
export function searchFields(
  review: WritebackReview,
  query: string,
): { source: WritebackSource; field: WritebackField }[] {
  const needle = normalize(query.trim());
  if (!needle) return [];
  return review.sources.flatMap((source) =>
    source.fields
      .filter((field) =>
        [
          field.label,
          field.entity_label,
          source.name,
          ...field.targets.flatMap((target) => [
            target.place,
            target.column_label,
          ]),
        ].some((text) => normalize(text).includes(needle)),
      )
      .map((field) => ({ source, field })),
  );
}

/** Something worth opening: a field from a source, or a check the caller may not run. */
export function reviewHasContent(
  review: WritebackReview | null | undefined,
): boolean {
  if (!review) return false;
  if (review.scope === "restricted") return true;
  return (
    review.sources.some(isVisible) ||
    summarize(review).blockedFields > 0 ||
    Boolean(review.sends?.length)
  );
}

/** Edits that will not reach a source, or a check the caller cannot run. */
export function reviewNeedsAttention(
  review: WritebackReview | null | undefined,
): boolean {
  if (!review) return false;
  return review.scope === "restricted" || summarize(review).blockedFields > 0;
}
