import { defineText, type LocalizedText } from "@/lib/i18n";

/** The anchor the export-ready email and the delete dialog link to. */
export const DATA_EXPORT_ANCHOR = "data-export";
export const DATA_EXPORT_PAGE = `/admin/billing-usage#${DATA_EXPORT_ANCHOR}`;

/** Bring the export section into view and focus it, or open its page. */
export function showDataExport(): void {
  const section = document.getElementById(DATA_EXPORT_ANCHOR);
  if (!section) {
    window.location.assign(DATA_EXPORT_PAGE);
    return;
  }
  window.history.replaceState(null, "", `#${DATA_EXPORT_ANCHOR}`);
  section.scrollIntoView({ block: "start" });
  section.focus({ preventScroll: true });
}

export const POLL_MS = 3_000;

export type DataExportStatus =
  "queued" | "running" | "stalled" | "completed" | "failed" | "cancelled";

export interface DataExport {
  id: string;
  status: DataExportStatus;
  stage: string | null;
  error: string | null;
  archive_bytes: number | null;
  table_count: number;
  row_count: number;
  file_count: number;
  unreadable_count: number;
  notification: "pending" | "sent" | "unavailable";
  work_units_done: number;
  work_units_total: number | null;
  created_at: string;
  completed_at: string | null;
  expires_at: string | null;
  expired_at: string | null;
  cancel_requested_at: string | null;
  downloadable: boolean;
}

export interface DataExportList {
  exports: DataExport[];
  retention_days: number;
}

export interface DataExportStarted {
  export: DataExport;
  created: boolean;
}

export interface DataExportLink {
  url: string;
  expires_in_seconds: number;
}

const ACTIVE: ReadonlySet<DataExportStatus> = new Set([
  "queued",
  "running",
  "stalled",
]);

const STATUS_LABELS: Record<DataExportStatus | "expired", LocalizedText> = {
  queued: defineText("Waiting to start"),
  running: defineText("Exporting"),
  stalled: defineText("Not responding"),
  completed: defineText("Ready"),
  failed: defineText("Failed"),
  cancelled: defineText("Cancelled"),
  expired: defineText("Expired"),
};

export function isActiveExport(run: DataExport): boolean {
  return ACTIVE.has(run.status);
}

/** Whole percent done, or null while the export has not planned its work. */
export function exportPercent(run: DataExport): number | null {
  if (!run.work_units_total) return null;
  return Math.min(
    100,
    Math.floor((run.work_units_done / run.work_units_total) * 100),
  );
}

export function exportStatusLabel(run: DataExport): LocalizedText {
  if (run.status === "completed" && !run.downloadable)
    return STATUS_LABELS.expired;
  return STATUS_LABELS[run.status];
}
