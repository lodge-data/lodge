import { defineSourceText } from "@/lib/i18n";

export interface PendingEmbeddingBackfillResult {
  document_id: string;
  status: string;
  execution_id?: string | null;
  chunk_count?: number | null;
  error?: string | null;
}

export interface PendingEmbeddingBackfillPlanRow {
  processing_error?: string | null;
}

export function backfillPlanReasonLabel(
  row: PendingEmbeddingBackfillPlanRow,
): string | null {
  return row.processing_error?.trim() || null;
}

export function backfillResultLabel(result: PendingEmbeddingBackfillResult): string {
  if (result.status === "queued") return defineSourceText("queued");
  if (result.status === "cancelled") return defineSourceText("cancelled");
  if (result.status === "processed") {
    return defineSourceText("{value0} chunks", { value0: result.chunk_count ?? 0 });
  }
  if (result.status === "skipped") return defineSourceText("skipped");
  if (result.status === "failed") return defineSourceText("failed");
  return result.status;
}
