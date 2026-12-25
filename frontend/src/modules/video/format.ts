/**
 * One timecode renderer for every video surface.
 *
 * The player, the Video info page, and the source picker all print the
 * same field, and each used to carry its own copy — which had already
 * drifted: one dropped the hours branch, so a 94-minute video read as
 * "94:03" in one place and "1:34:03" in another.
 *
 * This is a timecode (``1:34:03``), not the prose duration
 * ``formatDuration`` in ``@/lib/i18n/format`` renders ("1h 34m").
 */

/** ``m:ss``, or ``h:mm:ss`` once the video passes an hour. */
export function formatVideoTimecode(seconds: number): string {
  const safe = Math.max(0, Math.round(seconds));
  const hours = Math.floor(safe / 3600);
  const minutes = Math.floor((safe % 3600) / 60);
  const rest = safe % 60;
  return hours > 0
    ? `${hours}:${String(minutes).padStart(2, "0")}:${String(rest).padStart(2, "0")}`
    : `${minutes}:${String(rest).padStart(2, "0")}`;
}

/** The same timecode for a duration that may be unknown or unusable. */
export function formatVideoDuration(
  seconds: number | null | undefined,
  fallback: string,
): string {
  if (seconds == null || !Number.isFinite(seconds)) return fallback;
  return formatVideoTimecode(seconds);
}
