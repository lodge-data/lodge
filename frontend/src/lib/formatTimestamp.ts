import { getActiveLocale } from "@/lib/i18n";
/** Render an ISO-8601 timestamp in the user's locale, or an em
 * dash when the value is null/empty. Wraps the ``Date`` parse in
 * a try/catch so a malformed string from a stale server doesn't
 * crash the page — the raw string falls through instead. */
export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString(getActiveLocale());
  } catch {
    return iso;
  }
}
