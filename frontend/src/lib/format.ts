/** Locale-blind façade over the canonical i18n formatters. The
 * resolved locale here is the system locale, not the
 * branding/storage locale that ``useI18n()`` exposes — this
 * file is only for callers without a React context (sorters,
 * exporters, error renderers). New React code should read
 * formatters off ``useI18n()``. */
import {
  formatBytes as formatBytesI18n,
  formatDuration as formatDurationI18n,
  formatRelativeTime,
} from "./i18n/format";
import { getActiveLocale } from "@/lib/i18n";

function resolvedLocale(): string {
  return Intl.DateTimeFormat().resolvedOptions().locale;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString(getActiveLocale());
  } catch {
    return iso;
  }
}

export function formatNumber(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return value.toLocaleString(getActiveLocale());
}

export function formatUsd(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return `$${value.toFixed(value < 1 ? 4 : 2)}`;
}

export function formatBytes(bytes: number | null | undefined): string {
  return formatBytesI18n(bytes, resolvedLocale());
}

export function formatRelativeAge(iso: string | null | undefined): string {
  return formatRelativeTime(iso, resolvedLocale());
}

export function formatUptime(seconds: number | null | undefined): string {
  return formatDurationI18n(seconds, resolvedLocale());
}
