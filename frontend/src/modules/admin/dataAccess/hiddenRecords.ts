import { defineSourceText as i18nT } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/format";

export type SheetState = "needs_confirmation" | "confirming" | "releasing";

/** One record a sheet holds back, named for the person who may confirm it. */
export interface HeldRecord {
  id: string;
  /** "entity", "relationship", ... */
  kind: string;
  /** Its record type, such as "social_account". */
  type: string;
  name: string | null;
  added_at: string | null;
  changed_at: string | null;
  /** Up to three linked records the person may read, such as the athlete. */
  linked: string[];
  linked_total: number;
}

export interface WaitingSheet {
  key: string;
  mapping_id: string | null;
  /** The sheet's name as people know it. */
  name: string;
  /** The kind of record the sheet makes, such as "athlete". */
  makes: string | null;
  edited_in_lodge: boolean;
  /**
   * Its latest automatic refresh was refused until someone confirms it. It
   * may hide no record yet: the refused refresh wrote nothing.
   */
  updates_paused: boolean;
  records: number;
  state: SheetState;
  can_confirm: boolean;
  rules: {
    id: string;
    name: string;
    records: number;
    state: SheetState;
    can_confirm: boolean;
  }[];
  /** The hidden records by type, largest first, such as 15 "person". */
  types: { type: string; records: number }[];
  /**
   * The held records, most recently changed first, at most 50 (``records``
   * counts them all). Null when this person may not confirm the sheet: they
   * learn how many records it holds, never which.
   */
  held: HeldRecord[] | null;
}

export interface WaitingSheets {
  hidden: number;
  checking: number;
  sheets: WaitingSheet[];
}

export interface ConfirmResult {
  confirmed: number;
  not_allowed: string[];
  failed: { rule: string; reason: string }[];
}

/**
 * Sent on window after a sheet is confirmed from the hidden-records card, so
 * a rule's "What this rule trusts" list on the same page reloads.
 */
export const SHEET_CONFIRMED_EVENT = "lodge:access-sheet-confirmed";

/** "Roster (people)" for a sheet, "Added or changed in Lodge" for in-app writes. */
export function sheetTitle(sheet: WaitingSheet): string {
  if (sheet.edited_in_lodge) return i18nT("Added or changed in Lodge");
  if (!sheet.makes) return sheet.name;
  const makes = sheet.makes.replace(/_/g, " ").trim();
  if (/\brecords$/i.test(makes)) {
    return i18nT("{name} ({makes})", { name: sheet.name, makes });
  }
  if (/\brecord$/i.test(makes)) {
    return i18nT("{name} ({makes}s)", { name: sheet.name, makes });
  }
  return i18nT("{name} ({makes} records)", { name: sheet.name, makes });
}

/** The card shows while a record is hidden or any sheet's updates wait. */
export function hasWaitingSheets(data: WaitingSheets): boolean {
  return data.hidden > 0 || data.sheets.length > 0;
}

/** "15 person, 4 intake submission": what the hidden records are, by type. */
export function recordTypes(sheet: WaitingSheet): string {
  return sheet.types
    .map((item) =>
      i18nT("{count} {type}", {
        count: item.records,
        type: item.type.replace(/_/g, " "),
      }),
    )
    .join(", ");
}

/**
 * What still needs someone after pressing Confirm, or "" when nothing does:
 * the sheet's own status line already says it is being confirmed.
 */
export function confirmOutcome(result: ConfirmResult): string {
  const parts: string[] = [];
  if (result.not_allowed.length > 0)
    parts.push(
      i18nT(
        "You cannot confirm it for {names}. Ask a project admin who manages that access.",
        { names: result.not_allowed.join(", ") },
      ),
    );
  for (const item of result.failed)
    parts.push(
      i18nT("{rule} could not be confirmed: {reason}", {
        rule: item.rule,
        reason: item.reason,
      }),
    );
  return parts.join(" ");
}

const typeLabel = (type: string) => type.replace(/_/g, " ").trim();

/** "melracroft" for a named record, "Unnamed social account" otherwise. */
export function heldRecordName(record: HeldRecord): string {
  const name = record.name?.trim();
  if (name) return name;
  return i18nT("Unnamed {type}", { type: typeLabel(record.type) });
}

/** How many held records a row names before it counts the rest. */
const NAMED_IN_ROW = 3;

/** "Andrew Baker, Andre Thomas Jr", or "A, B, C and 9 more". */
export function heldSummary(sheet: WaitingSheet): string {
  const held = sheet.held ?? [];
  // A person and their athlete record share a name: said once.
  const names = [...new Set(held.map(heldRecordName))];
  const more =
    Math.max(names.length - NAMED_IN_ROW, 0) + (sheet.records - held.length);
  const named = names.slice(0, NAMED_IN_ROW).join(", ");
  return more > 0
    ? i18nT("{names} and {count} more", { names: named, count: more })
    : named;
}

export interface SheetGroup {
  /** The group as one sheet: its records and rules together. */
  sheet: WaitingSheet;
  members: WaitingSheet[];
}

/**
 * One entry per sheet as people know it. A sheet that makes two kinds of
 * record waits once for each, but it is one sheet with one answer.
 */
export function groupBySheet(sheets: WaitingSheet[]): SheetGroup[] {
  const groups = new Map<string, WaitingSheet[]>();
  for (const sheet of sheets) {
    const key = JSON.stringify([
      sheet.edited_in_lodge,
      sheet.name,
      sheet.state,
      sheet.can_confirm,
      sheet.held === null,
    ]);
    groups.set(key, [...(groups.get(key) ?? []), sheet]);
  }
  return [...groups.values()].map((members) => {
    const first = members[0]!;
    if (members.length === 1) return { sheet: first, members };
    const rules = new Map(
      members.flatMap((item) => item.rules).map((rule) => [rule.id, rule]),
    );
    return {
      members,
      sheet: {
        ...first,
        records: members.reduce((sum, item) => sum + item.records, 0),
        rules: [...rules.values()],
        types: members.flatMap((item) => item.types),
        held:
          first.held === null
            ? null
            : members.flatMap((item) => item.held ?? []),
      },
    };
  });
}

// A record changed within a minute of being added was written in one go.
const SAME_WRITE_MS = 60_000;

/** "Added Dec 12" for a new record, "Changed Dec 12" for one edited since. */
export function heldRecordWhen(
  record: HeldRecord,
  locale?: string,
): string | null {
  const added = record.added_at ? Date.parse(record.added_at) : NaN;
  const changed = record.changed_at ? Date.parse(record.changed_at) : NaN;
  const options = { month: "short", day: "numeric" } as const;
  if (Number.isNaN(added) && Number.isNaN(changed)) return null;
  if (
    Number.isNaN(changed) ||
    (!Number.isNaN(added) && changed - added < SAME_WRITE_MS)
  )
    return i18nT("Added {date}", {
      date: formatDateTime(added, locale, options),
    });
  return i18nT("Changed {date}", {
    date: formatDateTime(changed, locale, options),
  });
}

/** "Linked to Melra Croft", "Linked to A, B, C and 2 more", or null. */
export function heldRecordLinks(record: HeldRecord): string | null {
  if (record.linked.length === 0) return null;
  const names = record.linked.join(", ");
  const more = record.linked_total - record.linked.length;
  return more > 0
    ? i18nT("Linked to {names} and {count} more", { names, count: more })
    : i18nT("Linked to {names}", { names });
}

/**
 * What pressing Confirm does to these records, in the rules' own words, so
 * the person knows who will see them.
 */
export function confirmEffect(sheet: WaitingSheet): string {
  const names = sheet.rules.map((rule) => `"${rule.name}"`).join(", ");
  if (!names) return i18nT("Confirming shows these records again.");
  return sheet.rules.length === 1
    ? i18nT(
        "Confirming shows these records to the people {names} gives access to.",
        { names },
      )
    : i18nT(
        "Confirming shows these records to the people {names} give access to.",
        { names },
      );
}
