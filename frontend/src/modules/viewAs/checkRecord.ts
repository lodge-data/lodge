import { createContext, useContext } from "react";

import { defineSourceText as i18nT, getActiveLocale } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/format";
import {
  buildDisplayFacts,
  formatReferenceFactValue,
  hasDisplayValue,
  humanize,
} from "@/modules/network-analysis/entityDetailFacts";
import { assetOpenPath } from "@/modules/workspace/useOpenAsset";
import type { CheckResult, RecordDetail } from "./checksApi";

/** What the record rows of one check need beyond the result: details read for the viewer. */
export interface CheckRecords {
  projectId: string;
  records: Record<string, RecordDetail>;
}

export const CheckRecordsContext = createContext<CheckRecords>({
  projectId: "",
  records: {},
});

export const useCheckRecords = () => useContext(CheckRecordsContext);

export interface RecordIdentity {
  /** The record's own name, its subject when it has no name, or "Unnamed touchpoint summary". */
  title: string;
  /** Whether `title` names this record rather than only its type. */
  named: boolean;
  /** Facts and links that tell it apart, as short lines. */
  details: string[];
  /** Where it opens in Lodge, for a record the viewer can read. */
  href: string | null;
  /** False when the viewer cannot read the record, null when unknown. */
  readable: boolean | null;
}

const fold = (value: string) =>
  value.replace(/_/g, " ").replace(/\s+/g, " ").trim().toLocaleLowerCase();

/**
 * Whether a name only repeats the record's type: a touchpoint summary named
 * "Touchpoint summary", or one the check stored as "An unnamed touchpoint
 * summary" (``checks._names``).
 */
export function isTypeLabel(name: string, singular: string): boolean {
  const folded = fold(name);
  const type = fold(singular);
  return (
    folded === "" ||
    folded === type ||
    folded === `${type}s` ||
    folded === `an unnamed ${type}`
  );
}

const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;
const DATE_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/;

const isDate = (value: unknown): value is string =>
  typeof value === "string" && (DATE_ONLY.test(value) || DATE_TIME.test(value));

// The same shape as the row's "added" date beside it.
const NUMERIC_DATE = {
  year: "numeric",
  month: "numeric",
  day: "numeric",
} as const;

/** A fact's value as a record card reads it, with ISO dates in the reader's locale. */
export function factValue(key: string, value: unknown): string {
  if (typeof value === "string" && DATE_ONLY.test(value)) {
    return formatDateTime(`${value}T00:00:00Z`, getActiveLocale(), {
      ...NUMERIC_DATE,
      timeZone: "UTC",
      fallback: value,
    });
  }
  if (typeof value === "string" && DATE_TIME.test(value)) {
    return formatDateTime(value, getActiveLocale(), {
      ...NUMERIC_DATE,
      hour: "numeric",
      minute: "2-digit",
      fallback: value,
    });
  }
  return formatReferenceFactValue(key, value);
}

const capitalized = (value: string) =>
  value.charAt(0).toLocaleUpperCase() + value.slice(1);

/** Facts shown per record when its type's card does not choose them. */
const MAX_FACTS = 3;

// A property under one of these names reads as the record's title when it has no name.
const TITLE_KEY = /^(title|subject|topic|headline)(_|$)/i;

interface Title {
  text: string;
  /** The property the title was read from, so it is not repeated as a fact. */
  key: string | null;
}

/**
 * The record's title, as its record card would show it: the property its
 * type's card chose, then its own name, then a title-like property. A name
 * that only repeats the type does not count.
 */
function titleOf(
  storedName: string | undefined,
  detail: RecordDetail | undefined,
  singular: string,
): Title | null {
  const named = (value: unknown): value is string | number =>
    (typeof value === "string" || typeof value === "number") &&
    !isTypeLabel(String(value), singular);
  if (named(detail?.card_title))
    return { text: String(detail.card_title), key: null };
  for (const name of [detail?.name, storedName]) {
    if (named(name)) return { text: String(name), key: null };
  }
  const entry = Object.entries(detail?.properties ?? {}).find(
    ([key, value]) => TITLE_KEY.test(key) && named(value),
  );
  return entry ? { text: String(entry[1]), key: entry[0] } : null;
}

/**
 * The facts that tell the record apart: the fields its type's card chose, or
 * the record card's own facts, dates first, a few at most.
 */
function factsOf(
  detail: RecordDetail | undefined,
  title: Title | null,
): Array<[string, unknown]> {
  const properties = detail?.properties ?? {};
  if (detail?.card_fields) {
    return detail.card_fields
      .filter((key) => key !== title?.key && hasDisplayValue(properties[key]))
      .map((key) => [key, properties[key]]);
  }
  const facts = buildDisplayFacts(properties, title?.text ?? "").filter(
    ([key]) => key !== title?.key,
  );
  return [
    ...facts.filter(([, value]) => isDate(value)),
    ...facts.filter(([, value]) => !isDate(value)),
  ].slice(0, MAX_FACTS);
}

function linkedLine(detail: RecordDetail): string | null {
  const names = detail.linked ?? [];
  if (names.length === 0) return null;
  const more = (detail.linked_total ?? names.length) - names.length;
  return more > 0
    ? i18nT("Linked to {names} and {count} more", {
        names: names.join(", "),
        count: more,
      })
    : i18nT("Linked to {names}", { names: names.join(", ") });
}

/**
 * Who a listed record is: its title, the facts and links that tell it apart,
 * and where it opens. When the title came from a property, or there is none,
 * the record's type leads its details so it never reads as a bare type label.
 */
export function recordIdentity(
  id: string,
  storedName: string | undefined,
  detail: RecordDetail | undefined,
  singular: string,
  projectId: string,
): RecordIdentity {
  const title = titleOf(storedName, detail, singular);
  const linked = detail ? linkedLine(detail) : null;
  const details = [
    ...(title?.key ? [capitalized(singular)] : []),
    ...factsOf(detail, title).map(([key, value]) =>
      i18nT("{label}: {value}", {
        label: capitalized(humanize(key)),
        value: factValue(key, value),
      }),
    ),
    ...(linked ? [linked] : []),
  ];
  return {
    title: title?.text ?? i18nT("Unnamed {kind}", { kind: singular }),
    named: title !== null,
    details,
    href:
      detail?.readable && projectId
        ? assetOpenPath(detail.kind, projectId, id)
        : null,
    readable: detail ? detail.readable : null,
  };
}

/** What a listed record is, for the viewer, or null when the check names nothing about it. */
export function useCheckIdentity(
  id: string,
  result: CheckResult,
  singular: string,
) {
  const { projectId, records } = useCheckRecords();
  const stored = result.names[id];
  const detail = records[id];
  if (stored === undefined && detail === undefined) return null;
  return recordIdentity(id, stored, detail, singular, projectId);
}
