/** Locale-aware formatting helpers shared across the app.
 *
 * Pure functions take ``locale`` (and any other context) as
 * params so they work outside React — sorters, exporters,
 * snapshot serializers. The I18nProvider binds the active
 * locale and exposes the bound versions on ``useI18n()``.
 *
 * Every helper accepts a ``fallback`` option (defaulting to
 * ``"—"``) for null/undefined/NaN values so call sites don't
 * have to guard inputs themselves.
 */

const DEFAULT_FALLBACK = "—";

const BYTE_UNITS = ["B", "KB", "MB", "GB", "TB", "PB"] as const;

const RELATIVE_UNITS: Array<readonly [Intl.RelativeTimeFormatUnit, number]> = [
  ["year", 365 * 24 * 60 * 60 * 1000],
  ["month", 30 * 24 * 60 * 60 * 1000],
  ["day", 24 * 60 * 60 * 1000],
  ["hour", 60 * 60 * 1000],
  ["minute", 60 * 1000],
  ["second", 1000],
];

const DURATION_UNITS = [
  ["d", 86_400],
  ["h", 3_600],
  ["m", 60],
  ["s", 1],
] as const;

type DurationLabel = (typeof DURATION_UNITS)[number][0];

export interface FallbackOption {
  fallback?: string;
}

// The backend stores UTC in naive columns and some endpoints serialize
// them without an offset ("2026-08-30T19:28:13"). new Date() reads such
// strings as LOCAL time, which shifted every timestamp by the viewer's UTC
// offset — a run that just started rendered as "in 5 hours" in CDT. An
// offsetless ISO datetime from this API always means UTC.
const OFFSETLESS_ISO = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/;

function parseDate(
  value: string | number | Date | null | undefined,
): Date | null {
  if (value === null || value === undefined) return null;
  const normalized =
    typeof value === "string" && OFFSETLESS_ISO.test(value)
      ? `${value}Z`
      : value;
  const date =
    normalized instanceof Date ? normalized : new Date(normalized);
  return Number.isNaN(date.getTime()) ? null : date;
}

function stripFallback<T extends FallbackOption>(
  options: T | undefined,
): Omit<T, "fallback"> {
  if (!options) return {} as Omit<T, "fallback">;
  const rest = { ...options };
  delete rest.fallback;
  return rest;
}

/** Memoize ``Intl`` formatter instances per ``(locale, options)`` so a
 * 500-row table doesn't allocate 500 fresh formatters per render.
 * Keyed on ``JSON.stringify`` of the options object — cheap because
 * options bags here are tiny (≤ 5 keys). */
type IntlConstructor<T, O> = new (locales?: string, options?: O) => T;

const formatterCache = new Map<string, unknown>();

function cachedFormatter<T, O>(
  ctor: IntlConstructor<T, O>,
  kind: string,
  locale: string | undefined,
  options: O | undefined,
): T {
  const key = `${kind}|${locale ?? ""}|${options ? JSON.stringify(options) : ""}`;
  let cached = formatterCache.get(key) as T | undefined;
  if (!cached) {
    cached = new ctor(locale, options);
    formatterCache.set(key, cached);
  }
  return cached;
}

/** Locale-aware byte formatter. Uses 1024 (binary) units and
 * picks the largest unit where the value is >= 1. Renders one
 * decimal place when the result is < 10 and we crossed at least
 * one unit boundary, otherwise an integer. The numeric portion
 * goes through ``Intl.NumberFormat`` so decimal separators
 * follow the locale (``"1,5 MB"`` in fr, ``"1.5 MB"`` in en). */
export function formatBytes(
  bytes: number | null | undefined,
  locale?: string,
  options?: FallbackOption,
): string {
  if (
    bytes === null ||
    bytes === undefined ||
    Number.isNaN(bytes) ||
    !Number.isFinite(bytes)
  ) {
    return options?.fallback ?? DEFAULT_FALLBACK;
  }
  if (bytes === 0) return "0 B";
  const sign = bytes < 0 ? "-" : "";
  let v = Math.abs(bytes);
  let i = 0;
  while (v >= 1024 && i < BYTE_UNITS.length - 1) {
    v /= 1024;
    i += 1;
  }
  const fractionDigits = v < 10 && i > 0 ? 1 : 0;
  const formatted = cachedFormatter(Intl.NumberFormat, "n", locale, {
    minimumFractionDigits: fractionDigits,
    maximumFractionDigits: fractionDigits,
  }).format(v);
  return `${sign}${formatted} ${BYTE_UNITS[i]}`;
}

export interface RelativeTimeOptions extends FallbackOption {
  /** Reference instant for the diff. Defaults to ``new Date()``.
   * Override in tests so output is deterministic. */
  now?: Date | number;
  style?: "long" | "short" | "narrow";
}

/** Locale-aware "X ago" / "in X" formatter. Picks the largest
 * unit where the magnitude is >= 1 (capped at year). Defers to
 * ``Intl.RelativeTimeFormat`` with ``numeric: "auto"`` so locales
 * return their idiomatic forms (``"hier"`` in fr) instead of bare
 * counts. */
export function formatRelativeTime(
  value: string | number | Date | null | undefined,
  locale?: string,
  options?: RelativeTimeOptions,
): string {
  const date = parseDate(value);
  if (!date) return options?.fallback ?? DEFAULT_FALLBACK;

  const nowMs =
    options?.now instanceof Date
      ? options.now.getTime()
      : (options?.now ?? Date.now());
  const diffMs = date.getTime() - nowMs;
  const absMs = Math.abs(diffMs);

  const rtf = cachedFormatter(Intl.RelativeTimeFormat, "rt", locale, {
    numeric: "auto",
    style: options?.style ?? "long",
  });

  for (const [unit, ms] of RELATIVE_UNITS) {
    if (absMs >= ms || unit === "second") {
      return rtf.format(Math.round(diffMs / ms), unit);
    }
  }
  return rtf.format(0, "second");
}

export interface PercentOptions
  extends FallbackOption, Omit<Intl.NumberFormatOptions, "style"> {}

/** Locale-aware percentage formatter. Input is the 0..1 ratio
 * (``0.85`` -> ``"85%"``). Defaults to integer percent; pass
 * ``maximumFractionDigits`` for finer precision. */
export function formatPercent(
  value: number | null | undefined,
  locale?: string,
  options?: PercentOptions,
): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return options?.fallback ?? DEFAULT_FALLBACK;
  }
  return cachedFormatter(Intl.NumberFormat, "p", locale, {
    style: "percent",
    minimumFractionDigits: 0,
    maximumFractionDigits: 0,
    ...stripFallback(options),
  }).format(value);
}

export interface CompactNumberOptions
  extends FallbackOption, Omit<Intl.NumberFormatOptions, "notation"> {}

/** Locale-aware compact number formatter (``1500`` -> ``"1.5K"``
 * in en, ``"1,5 k"`` in fr). */
export function formatCompactNumber(
  value: number | null | undefined,
  locale?: string,
  options?: CompactNumberOptions,
): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return options?.fallback ?? DEFAULT_FALLBACK;
  }
  return cachedFormatter(Intl.NumberFormat, "c", locale, {
    notation: "compact",
    maximumFractionDigits: 1,
    ...stripFallback(options),
  }).format(value);
}

export type NumberOptions = FallbackOption & Intl.NumberFormatOptions;

/** Plain locale-aware number formatter. Wrapper around
 * ``Intl.NumberFormat`` that handles null/undefined/NaN
 * uniformly with the rest of the helpers. */
export function formatNumber(
  value: number | null | undefined,
  locale?: string,
  options?: NumberOptions,
): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return options?.fallback ?? DEFAULT_FALLBACK;
  }
  return cachedFormatter(
    Intl.NumberFormat,
    "n",
    locale,
    stripFallback(options),
  ).format(value);
}

export type DateTimeOptions = FallbackOption & Intl.DateTimeFormatOptions;

/** Plain locale-aware datetime formatter. Wraps
 * ``Intl.DateTimeFormat``. */
export function formatDateTime(
  value: string | number | Date | null | undefined,
  locale?: string,
  options?: DateTimeOptions,
): string {
  const date = parseDate(value);
  if (!date) return options?.fallback ?? DEFAULT_FALLBACK;
  return cachedFormatter(
    Intl.DateTimeFormat,
    "dt",
    locale,
    stripFallback(options),
  ).format(date);
}

export interface DurationOptions extends FallbackOption {
  /** Largest unit to render. Defaults to ``"day"``; values larger
   * than this collapse into the largest unit. */
  largestUnit?: "day" | "hour" | "minute" | "second";
  /** How many units to render (``2`` -> ``"1h 5m"``,
   * ``1`` -> ``"1h"``). Defaults to ``2``. */
  parts?: 1 | 2 | 3;
}

/** Compose-style elapsed-time formatter (``"5m 30s"``,
 * ``"1h 5m"``, ``"3d 12h"``). Independent of
 * ``Intl.DurationFormat`` because that API is Stage-3 and not
 * available in all browsers we target. */
export function formatDuration(
  seconds: number | null | undefined,
  locale?: string,
  options?: DurationOptions,
): string {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) {
    return options?.fallback ?? DEFAULT_FALLBACK;
  }
  let remaining = Math.floor(Math.abs(seconds));
  const parts = options?.parts ?? 2;
  const largestLabel: DurationLabel = (options?.largestUnit?.[0] ??
    "d") as DurationLabel;
  const startIndex = DURATION_UNITS.findIndex(
    ([label]) => label === largestLabel,
  );

  const fmt = cachedFormatter(Intl.NumberFormat, "n", locale, {
    maximumFractionDigits: 0,
  });
  const segments: string[] = [];
  for (let i = startIndex; i < DURATION_UNITS.length; i += 1) {
    const [label, unitSeconds] = DURATION_UNITS[i];
    const count = Math.floor(remaining / unitSeconds);
    if (segments.length === 0 && count === 0 && i < DURATION_UNITS.length - 1) {
      continue;
    }
    segments.push(`${fmt.format(count)}${label}`);
    remaining -= count * unitSeconds;
    if (segments.length >= parts) break;
  }
  return segments.join(" ");
}

/** Resolve the user's IANA timezone (``"America/New_York"``). */
export function getUserTimeZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone;
}

/** Format a date in a specific IANA timezone. Pulls together
 * ``locale`` and ``timeZone`` so callers rendering snapshots in
 * a known zone (audit logs at UTC, scheduled tasks in tenant
 * zone) don't have to compose ``Intl.DateTimeFormat`` themselves. */
export function formatDateTimeInZone(
  value: string | number | Date | null | undefined,
  locale: string | undefined,
  timeZone: string,
  options?: DateTimeOptions,
): string {
  const date = parseDate(value);
  if (!date) return options?.fallback ?? DEFAULT_FALLBACK;
  return cachedFormatter(Intl.DateTimeFormat, "dt", locale, {
    ...stripFallback(options),
    timeZone,
  }).format(date);
}
