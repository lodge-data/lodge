import { IconRotateClockwise } from "@tabler/icons-react";
import { useState } from "react";
import { apiFetch } from "@/api/client";
import {
  backfillPlanReasonLabel,
  backfillResultLabel,
  type PendingEmbeddingBackfillResult,
} from "./AdminPendingEmbeddingBackfillModel";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface PendingEmbeddingBackfillPlanRow {
  document_id: string;
  project_id: string | null;
  title: string | null;
  source_path: string;
  processing_error?: string | null;
}

interface PendingEmbeddingBackfillResponse {
  dry_run: boolean;
  project_id: string | null;
  planned: PendingEmbeddingBackfillPlanRow[];
  total: number;
  succeeded: number;
  failed: number;
  results: PendingEmbeddingBackfillResult[];
}

export function PendingEmbeddingBackfillPanel() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [projectId, setProjectId] = useState("");
  const [limit, setLimit] = useState(100);
  const [loading, setLoading] = useState<"plan" | "run" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<PendingEmbeddingBackfillResponse | null>(
    null,
  );

  async function submit(dryRun: boolean) {
    setLoading(dryRun ? "plan" : "run");
    setError(null);
    try {
      const response = await apiFetch<PendingEmbeddingBackfillResponse>(
        "/admin/assets/documents/pending-embedding/backfill",
        {
          method: "POST",
          body: JSON.stringify({
            dry_run: dryRun,
            limit,
            project_id: projectId.trim() || null,
          }),
        },
      );
      setResult(response);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to backfill pending document embeddings"),
      );
    } finally {
      setLoading(null);
    }
  }

  async function cancelExecution(executionId: string) {
    setError(null);
    try {
      await apiFetch(`/admin/assets/executions/${executionId}/cancel`, {
        method: "POST",
      });
      setResult((current) =>
        current
          ? {
              ...current,
              results: current.results.map((item) =>
                item.execution_id === executionId
                  ? { ...item, status: "cancelled" }
                  : item,
              ),
            }
          : current,
      );
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to cancel queued execution"),
      );
    }
  }

  const queuedCount =
    result?.results.filter((item) => item.status === "queued").length ?? 0;
  const skippedCount =
    result?.results.filter((item) => item.status === "skipped").length ?? 0;

  return (
    <div className="border-border mb-3 rounded border p-3">
      <div className="mb-2 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <IconRotateClockwise className="h-4 w-4 text-emerald-500" />
          <div>
            <div className="text-foreground text-xs font-semibold">
              {i18nT("Document embedding backfill")}
            </div>
            <div className="text-muted-foreground text-caption">
              {i18nT(
                "Queue blob-preserved uploads for the asset worker after embeddings are configured.",
              )}
            </div>
          </div>
        </div>
        {result ? (
          <span className="text-muted-foreground text-caption">
            {i18nRich("{value0} planned {value1}", {
              value0: result.total,
              value1: !result.dry_run
                ? i18nT(
                    " · {queuedCount, plural, one {# queued} other {# queued}} · {skippedCount, plural, one {# skipped} other {# skipped}} · {failedCount, plural, one {# failed} other {# failed}}",
                    {
                      queuedCount,
                      skippedCount,
                      failedCount: result.failed,
                    },
                  )
                : "",
            })}
          </span>
        ) : null}
      </div>
      <div className="grid gap-2 md:grid-cols-[minmax(0,1fr)_120px_auto]">
        <label className="block">
          <span className="text-muted-foreground mb-1 block text-caption">
            {i18nT("Project scope")}
          </span>
          <input
            value={projectId}
            onChange={(event) => setProjectId(event.target.value)}
            placeholder={i18nT("All projects")}
            className="border-border bg-background h-8 w-full rounded border px-2 text-xs"
            data-testid="pending-embedding-project"
          />
        </label>
        <label className="block">
          <span className="text-muted-foreground mb-1 block text-caption">
            {i18nT("Limit")}
          </span>
          <input
            type="number"
            min={1}
            max={500}
            value={limit}
            onChange={(event) => setLimit(Number(event.target.value) || 1)}
            className="border-border bg-background h-8 w-full rounded border px-2 text-xs"
            data-testid="pending-embedding-limit"
          />
        </label>
        <div className="flex items-end gap-1">
          <button
            type="button"
            onClick={() => void submit(true)}
            disabled={loading !== null}
            className="border-border hover:bg-surface-hover h-8 rounded border px-2 text-xs disabled:opacity-50"
            data-testid="pending-embedding-plan"
          >
            {loading === "plan" ? i18nT("Planning") : i18nT("Plan")}
          </button>
          <button
            type="button"
            onClick={() => void submit(false)}
            disabled={loading !== null}
            className="bg-primary text-primary-foreground hover:bg-primary/90 h-8 rounded px-2 text-xs disabled:opacity-50"
            data-testid="pending-embedding-run"
          >
            {loading === "run" ? i18nT("Queueing") : i18nT("Queue")}
          </button>
        </div>
      </div>
      {error ? (
        <div className="border-destructive/30 bg-destructive/10 text-destructive mt-2 rounded border px-2 py-1 text-caption">
          {error}
        </div>
      ) : null}
      {result ? (
        <div
          className="border-border mt-2 max-h-52 overflow-auto rounded border"
          data-testid="pending-embedding-summary"
        >
          {result.planned.length === 0 ? (
            <div className="text-muted-foreground px-2 py-2 text-xs">
              {i18nT("No pending embedding documents found.")}
            </div>
          ) : (
            result.planned.map((row) => {
              const run = result.results.find(
                (item) => item.document_id === row.document_id,
              );
              const reason = backfillPlanReasonLabel(row);
              return (
                <div
                  key={row.document_id}
                  className="border-border border-b px-2 py-1.5 text-xs last:border-b-0"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-foreground min-w-0 truncate font-medium">
                      {row.title || row.source_path}
                    </span>
                    <div className="flex shrink-0 items-center gap-1">
                      <span className="text-muted-foreground">
                        {run ? backfillResultLabel(run) : i18nT("planned")}
                      </span>
                      {run?.execution_id && run.status === "queued" ? (
                        <button
                          type="button"
                          onClick={() =>
                            void cancelExecution(run.execution_id!)
                          }
                          className="text-muted-foreground hover:text-foreground rounded px-1 text-caption"
                        >
                          {i18nT("Cancel")}
                        </button>
                      ) : null}
                    </div>
                  </div>
                  <div className="text-muted-foreground truncate text-caption">
                    {row.project_id ?? i18nT("no project")} · {row.source_path}
                  </div>
                  {reason ? (
                    <div className="text-muted-foreground truncate text-caption">
                      {reason}
                    </div>
                  ) : null}
                </div>
              );
            })
          )}
        </div>
      ) : null}
    </div>
  );
}
