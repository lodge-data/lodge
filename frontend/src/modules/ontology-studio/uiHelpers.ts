export { useDebounced } from "@/hooks/useDebounced";
import type { StatusTone } from "./ui";

/** Shared mapping for run/batch/proposal lifecycle words -> tones. */
export function lifecycleTone(status: string): StatusTone {
  const value = status.toLowerCase();
  if (["running", "queued", "cancelling", "processing"].includes(value))
    return "active";
  if (["completed", "succeeded", "applied", "approved", "active"].includes(value))
    return "success";
  if (["paused", "proposed", "pending", "draft"].includes(value)) return "warning";
  if (["failed", "cancelled", "rejected", "dead_letter", "error"].includes(value))
    return "danger";
  return "neutral";
}

/**
 * Compact count for badges and tab chips: 524482 -> "524k". Full numbers
 * belong in data tables; chrome uses the compact form so labels never
 * truncate around a six-digit badge.
 */
export function compactCount(value: number): string {
  if (value < 1_000) return String(value);
  if (value < 10_000) return `${(value / 1_000).toFixed(1).replace(/\.0$/, "")}k`;
  if (value < 1_000_000) return `${Math.round(value / 1_000)}k`;
  return `${(value / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
}

/** CompletenessAsset.status carries coverage words lifecycleTone does not know
 * (up_to_date, missing_mapping, ...), so its tones are mapped here. */
export function coverageTone(status: string): StatusTone {
  switch (status) {
    case "up_to_date":
      return "success";
    case "running":
      return "active";
    case "failed":
    case "blocked":
      return "danger";
    case "stale":
    case "partial":
    case "needs_review":
    case "contract_incomplete":
    case "missing_mapping":
      return "warning";
    default:
      return "neutral";
  }
}
