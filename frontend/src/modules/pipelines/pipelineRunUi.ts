/**
 * Tiny helpers shared across the Design / Live / History tabs on the
 * pipeline detail view.
 *
 * Status pill tokens map managed-pipeline run statuses to Tailwind
 * classes that match the existing ``statusTone`` palette in
 * ``managedPipelineUi.ts``; the difference is shape (a full background +
 * border pill rather than a foreground colour), which is what the
 * pipeline-detail header / per-node card uses.
 */

import type { ManagedPipelineRunNodeRead } from "./api";

/** Per-status pill class names. ``running`` pulses via Tailwind's
 *  ``animate-pulse`` so a long-running step looks alive without
 *  needing a separate spinner element on every card. */
export function statusPillClasses(status: string | null | undefined): string {
  switch (status) {
    case "succeeded":
    case "complete":
      return "bg-emerald-50 text-emerald-800 border border-emerald-300 dark:bg-emerald-900/20 dark:text-emerald-300";
    case "running":
      return "bg-amber-50 text-amber-800 border border-amber-400 animate-pulse dark:bg-amber-900/20 dark:text-amber-300";
    case "failed":
      return "bg-red-50 text-red-800 border border-red-400 dark:bg-red-900/20 dark:text-red-300";
    case "cancelled":
      return "bg-stone-100 text-stone-700 border border-stone-300 dark:bg-stone-900/40 dark:text-stone-300";
    case "skipped":
      return "bg-stone-50 text-stone-600 border border-stone-200 dark:bg-stone-900/30 dark:text-stone-400";
    case "pending":
    default:
      return "bg-stone-50 text-stone-600 border border-stone-300 dark:bg-stone-900/30 dark:text-stone-400";
  }
}

/**
 * Pick the live "progress fraction" for a node, when it makes sense.
 * - connector_sync: processed / total files (during ``processing_source_files`` phase)
 * - transform_run: 1 when row_count is known, else 0
 * Returns a number in [0, 1] or null if the node has no meaningful denominator.
 */
export function nodeProgressFraction(
  node: ManagedPipelineRunNodeRead,
): number | null {
  const counts = node.counts ?? {};
  if (node.node_type === "connector_sync") {
    const total = numberCount(counts, "total_files");
    if (total === null || total <= 0) return null;
    const processed = numberCount(counts, "processed_files") ?? 0;
    const skipped = numberCount(counts, "skipped_files") ?? 0;
    const failed = numberCount(counts, "failed_files") ?? 0;
    const done = Math.min(total, processed + skipped + failed);
    return done / total;
  }
  if (node.status === "succeeded") return 1;
  if (node.status === "running") return 0.2; // indeterminate marker
  return null;
}

/** Read a numeric value from a JSONB-style counts dict; returns null
 *  when the key is missing or non-numeric so callers can fall back. */
export function numberCount(
  counts: Record<string, unknown>,
  key: string,
): number | null {
  const raw = counts?.[key];
  if (typeof raw === "number" && Number.isFinite(raw)) return raw;
  if (typeof raw === "string" && raw !== "" && Number.isFinite(Number(raw))) {
    return Number(raw);
  }
  return null;
}

/** Read the canonical "rows / files processed" tally for a node, regardless
 *  of node_type. Used for the per-card progress line. */
export function processedTally(node: ManagedPipelineRunNodeRead): number {
  return (
    numberCount(node.counts ?? {}, "processed_files") ??
    numberCount(node.counts ?? {}, "row_count") ??
    numberCount(node.counts ?? {}, "rows_processed") ??
    numberCount(node.counts ?? {}, "entity_count") ??
    0
  );
}

export function skippedTally(node: ManagedPipelineRunNodeRead): number {
  return numberCount(node.counts ?? {}, "skipped_files") ?? 0;
}

export function failedTally(node: ManagedPipelineRunNodeRead): number {
  return (
    numberCount(node.counts ?? {}, "failed_files") ??
    numberCount(node.counts ?? {}, "failed_row_count") ??
    0
  );
}

/** Duration in seconds, when both timestamps are present. */
export function durationSeconds(
  node: ManagedPipelineRunNodeRead,
): number | null {
  if (!node.started_at || !node.completed_at) return null;
  const start = Date.parse(node.started_at);
  const end = Date.parse(node.completed_at);
  if (Number.isNaN(start) || Number.isNaN(end)) return null;
  return Math.max(0, (end - start) / 1000);
}

/** Human-readable elapsed string for the run header (e.g. "1m 04s"). */
export function formatElapsed(
  startedAt: string | null,
  completedAt: string | null,
): string | null {
  if (!startedAt) return null;
  const start = Date.parse(startedAt);
  if (Number.isNaN(start)) return null;
  const end = completedAt ? Date.parse(completedAt) : Date.now();
  if (Number.isNaN(end)) return null;
  return formatSecondsShort((end - start) / 1000);
}

/** "42s" or "3m 07s". */
export function formatSecondsShort(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s}s`;
  return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
}
