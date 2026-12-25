import type { I18nContextValue } from "@/lib/i18n/context";
import { formatFactValue } from "@/modules/network-analysis/entityDetailFacts";
import type { AggregateHow } from "./valueMenuRequest";
import type {
  BreakdownDimension,
  BreakdownField,
  BreakdownGroup,
  ValueBreakdown,
} from "./valueBreakdownApi";

export type BreakdownI18n = Pick<
  I18nContextValue,
  "t" | "locale" | "formatNumber" | "formatDateTime" | "formatPercent"
>;

/** A measure amount as the menu shows it: grouped digits, at most two decimals. */
export function amountText(value: number | null | undefined, i18n: BreakdownI18n): string {
  return i18n.formatNumber(value, { maximumFractionDigits: 2 });
}

/** A record value in a breakdown cell. */
export function fieldValueText(value: unknown, field: BreakdownField, i18n: BreakdownI18n): string {
  if (value === null || value === undefined || value === "") return "";
  if (field.value_type === "number" && typeof value === "number") return amountText(value, i18n);
  if (field.value_type === "boolean" && typeof value === "boolean") {
    return value ? i18n.t("Yes") : i18n.t("No");
  }
  if (field.value_type === "date" && typeof value === "string") {
    const dateOnly = /^\d{4}-\d{2}-\d{2}$/.test(value);
    return i18n.formatDateTime(dateOnly ? `${value}T00:00:00Z` : value, {
      dateStyle: "medium",
      ...(dateOnly ? { timeZone: "UTC" } : {}),
      fallback: value,
    });
  }
  return formatFactValue(value);
}

/** A group's name: the stored one, or the menu's for months, years, yes/no and "not set". */
export function groupName(
  dimension: Pick<BreakdownDimension, "kind">,
  group: Pick<BreakdownGroup, "key" | "label">,
  i18n: BreakdownI18n,
): string {
  if (!group.key) return i18n.t("Not set");
  if (dimension.kind === "month" && /^\d{4}-\d{2}$/.test(group.key)) {
    return i18n.formatDateTime(`${group.key}-01T00:00:00Z`, {
      month: "short",
      year: "numeric",
      timeZone: "UTC",
      fallback: group.key,
    });
  }
  if (dimension.kind === "boolean") {
    if (group.key === "true") return i18n.t("Yes");
    if (group.key === "false") return i18n.t("No");
  }
  return group.label ?? group.key;
}

/** A group's share of the current drill level: of the measure when there is
 *  one and it is positive, else of the record count. Between 0 and 1. */
export function groupShare(group: BreakdownGroup, breakdown: ValueBreakdown): number {
  const total = breakdown.filtered_total;
  const share =
    breakdown.measure && total !== null && total > 0 && group.total !== null
      ? group.total / total
      : breakdown.filtered > 0
        ? group.count / breakdown.filtered
        : 0;
  return Math.min(1, Math.max(0, share));
}

/** "95 Invoice records", or "95 records" when the inputs are of several types. */
export function recordsPhrase(count: number, breakdown: ValueBreakdown, i18n: BreakdownI18n): string {
  const only = breakdown.types.length === 1 ? breakdown.types[0]?.label : null;
  return only
    ? i18n.t("{count, plural, one {# {noun} record} other {# {noun} records}}", { count, noun: only })
    : i18n.t("{count, plural, one {# record} other {# records}}", { count });
}

/** The current level's records, with their measure total when there is one:
 *  "$12,400 Amount over 8 Invoice records". */
export function filteredPhrase(breakdown: ValueBreakdown, i18n: BreakdownI18n): string {
  const records = recordsPhrase(breakdown.filtered, breakdown, i18n);
  return breakdown.measure && breakdown.filtered_total !== null
    ? i18n.t("{amount} {measure} over {records}", {
        amount: amountText(breakdown.filtered_total, i18n),
        measure: breakdown.measure.label,
        records,
      })
    : records;
}

const listFormats = new Map<string, Intl.ListFormat>();

function joined(items: string[], locale: string): string {
  let format = listFormats.get(locale);
  if (!format) {
    format = new Intl.ListFormat(locale, { style: "long", type: "conjunction" });
    listFormats.set(locale, format);
  }
  return format.format(items);
}

/**
 * How the value was made, in one sentence. When the app said (`how`), it is
 * said its way: "Sum of Amount over 95 Invoice records where status is open".
 * When it did not, the menu says only what it knows: which properties of which
 * records the app read.
 */
export function howSentence(
  how: AggregateHow | undefined,
  breakdown: ValueBreakdown,
  i18n: BreakdownI18n,
): string {
  const { t } = i18n;
  const records = recordsPhrase(breakdown.contributors.shown, breakdown, i18n);
  const measure = breakdown.measure?.label ?? null;
  let sentence: string;
  if (!how) {
    const reads = breakdown.reads.map((field) => field.label);
    return reads.length
      ? t("Computed by the app from {fields} of {records}", { fields: joined(reads, i18n.locale), records })
      : t("Computed by the app from {records}", { records });
  }
  switch (how.op) {
    case "count":
      sentence = t("Count of {records}", { records });
      break;
    case "sum":
      sentence = measure ? t("Sum of {measure} over {records}", { measure, records }) : t("Sum over {records}", { records });
      break;
    case "average":
      sentence = measure
        ? t("Average {measure} over {records}", { measure, records })
        : t("Average over {records}", { records });
      break;
    case "min":
      sentence = measure
        ? t("Lowest {measure} among {records}", { measure, records })
        : t("Lowest value among {records}", { records });
      break;
    case "max":
      sentence = measure
        ? t("Highest {measure} among {records}", { measure, records })
        : t("Highest value among {records}", { records });
      break;
    case "completeness":
      sentence = t("Share of {records} with every value filled in", { records });
      break;
    default:
      sentence = t("Computed by the app from {records}", { records });
  }
  return how.where ? t("{sentence} where {where}", { sentence, where: how.where }) : sentence;
}

/**
 * Whether the value the app computed is the plain sum of the measure over
 * every input. Said only when the app did not describe the value, or
 * described it as an unfiltered sum, and only from the number the app
 * passed, never from its formatted text. ``null`` when there is nothing to
 * compare.
 */
export function shownSumCheck(
  how: AggregateHow | undefined,
  value: number | undefined,
  breakdown: ValueBreakdown,
): "matches" | "differs" | null {
  const measure = breakdown.measure;
  if (value === undefined || !measure || measure.counted === 0) return null;
  if (how && (how.op !== "sum" || how.where)) return null;
  // The server adds in another order than the app did; allow for that only.
  const tolerance = 1e-9 * Math.max(1, Math.abs(measure.total));
  return Math.abs(value - measure.total) <= tolerance ? "matches" : "differs";
}
