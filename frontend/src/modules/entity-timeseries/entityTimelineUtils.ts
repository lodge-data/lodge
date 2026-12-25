import { formatAtUnit, type TimeUnit } from "./timelineScale";
import { getActiveLocale } from "@/lib/i18n";

export interface TimeSeriesPropertySummary {
  property_name: string;
  value_type?: "number" | "string" | "boolean" | "datetime";
  /** >1 means this entity was merged and its timeline spans several sources. */
  source_count: number;
}

/**
 * Every granularity the timeseries service buckets by. The frontend used to
 * offer only four of these, so sub-hour data had no scale that could express
 * it: a camera reporting several times a second could only be asked for whole
 * days.
 */
const GRANULARITIES = [
  "raw",
  "minute",
  "hour",
  "day",
  "month",
  "year",
] as const;
export type Granularity = (typeof GRANULARITIES)[number];
export { GRANULARITIES };

/** The unit each granularity's labels should be rendered at. */
const GRANULARITY_UNIT: Record<Granularity, TimeUnit> = {
  raw: "second",
  minute: "minute",
  hour: "hour",
  day: "day",
  month: "month",
  year: "year",
};

/**
 * Widest span the service accepts per granularity, mirroring MAX_QUERY_SPAN in
 * ontology/timeseries/service.py. Exceeding one is a 400, so the fitted window
 * below is clamped rather than sent optimistically.
 */
export const MAX_SPAN_DAYS: Record<Granularity, number> = {
  raw: 365 * 10,
  minute: 365 * 10,
  hour: 365 * 10,
  day: 365 * 50,
  month: 365 * 200,
  year: 365 * 200,
};

/** How far back to look when the entity's own range is not known yet. */
const FALLBACK_SPAN_DAYS: Record<Granularity, number> = {
  raw: 7,
  minute: 30,
  hour: 365,
  day: 365 * 10,
  month: 365 * 60,
  year: 365 * 60,
};

const DAY_SECONDS = 86_400;

/**
 * The window to query for one property's history.
 *
 * Fitted to the interval the entity was actually observed in, padded by one
 * tenth so the first and last points are not flush against the edge. The old
 * behaviour asked for a fixed forty-five to sixty years ending at the current
 * year, which for recent high-frequency data meant scanning decades of empty
 * range to return a handful of points, and reported "no observations in the
 * last 60 years" when the data was seconds old.
 */
export function queryWindow(
  granularity: Granularity,
  range?: { startEpochSeconds: number; endEpochSeconds: number } | null,
): { start: string; end: string } {
  const maxSpanSeconds = MAX_SPAN_DAYS[granularity] * DAY_SECONDS;
  if (range) {
    const span = Math.max(range.endEpochSeconds - range.startEpochSeconds, 0);
    const pad = Math.max(span / 10, 1);
    const start = range.startEpochSeconds - pad;
    const end = range.endEpochSeconds + pad;
    // Clamp from the END so the most recent data survives the trim.
    const clampedStart = Math.max(start, end - maxSpanSeconds);
    return { start: isoOf(clampedStart), end: isoOf(end) };
  }
  const now = Math.floor(Date.now() / 1_000);
  const span = Math.min(
    FALLBACK_SPAN_DAYS[granularity] * DAY_SECONDS,
    maxSpanSeconds,
  );
  return { start: isoOf(now - span), end: isoOf(now + DAY_SECONDS) };
}

function isoOf(epochSeconds: number): string {
  return new Date(Math.round(epochSeconds) * 1_000).toISOString();
}

export function formatValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "number") return value.toLocaleString(getActiveLocale());
  return String(value);
}

const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})/;

/**
 * Label one point in a property's history.
 *
 * Two regimes, because a calendar bucket and an instant are different things.
 *
 * Day and coarser are read LEXICALLY, straight off the string. A naive
 * timestamp like "1995-01-01T00:00:00" is parsed as local time by
 * `Date.parse`, so anywhere east of Greenwich it would report 1994. A yearly
 * bucket is a calendar fact and must not move with the viewer.
 *
 * Sub-day buckets are real instants, so they parse and render in local time,
 * keeping the time of day. Truncating those to a calendar date made
 * consecutive observations one second apart render as an identical string.
 */
export function formatStamp(iso: string, granularity: Granularity): string {
  if (
    granularity === "day" ||
    granularity === "month" ||
    granularity === "year"
  ) {
    const parts = ISO_DATE.exec(iso);
    if (!parts) return iso;
    const [, year, month, day] = parts;
    if (granularity === "year") return year;
    if (granularity === "month") return `${year}-${month}`;
    return `${year}-${month}-${day}`;
  }
  const parsed = Date.parse(iso);
  if (Number.isNaN(parsed)) return iso;
  return formatAtUnit(
    Math.floor(parsed / 1_000),
    GRANULARITY_UNIT[granularity],
  );
}

/** The granularity whose buckets match a scale's unit. */
export function granularityForUnit(unit: TimeUnit): Granularity {
  return unit === "second" ? "raw" : unit;
}

/** ``team_rank_history`` -> ``Team Rank``. Property names are written for
 *  machines; a profile row is read by a person. */
export function humanizeProperty(propertyName: string): string {
  return propertyName
    .replace(/_history$/, "")
    .replace(/_/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}
