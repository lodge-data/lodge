import {
  IconAlertTriangle,
  IconLoader2,
  IconPlayerPlay,
  IconRefresh,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import {
  explainExecutionError,
  formatAssetKey,
  formatPartitionLabel,
} from "./formatters";
import type {
  AssetGraphExecutionRow,
  AssetGraphExecutionsResponse,
  MaterializeResponse,
} from "./types";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function AssetGraphExecutionQueue() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [data, setData] = useState<AssetGraphExecutionsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [retrying, setRetrying] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await apiFetch<AssetGraphExecutionsResponse>(
        "/admin/assets/executions?queue=true&limit=10",
      );
      setData(response);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load graph execution queue"),
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function retry(row: AssetGraphExecutionRow) {
    setRetrying(row.id);
    setError(null);
    try {
      await apiFetch<MaterializeResponse>(
        `/admin/assets/executions/${encodeURIComponent(row.id)}/retry`,
        { method: "POST" },
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Retry failed"));
    } finally {
      setRetrying(null);
    }
  }

  async function cancel(row: AssetGraphExecutionRow) {
    setCancelling(row.id);
    setError(null);
    try {
      await apiFetch<AssetGraphExecutionsResponse>(
        `/admin/assets/executions/${encodeURIComponent(row.id)}/cancel`,
        { method: "POST" },
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Cancel failed"));
    } finally {
      setCancelling(null);
    }
  }

  const rows = data?.rows ?? [];
  return (
    <div className="border-border mb-3 rounded border p-3">
      <div className="mb-2 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <IconAlertTriangle className="h-4 w-4 text-rose-400" />
          <div>
            <div className="text-foreground text-xs font-semibold">
              {i18nT("Asset execution queue")}
            </div>
            <div className="text-muted-foreground text-caption">
              {i18nT(
                "Queued, running, cancelled, and failed compute jobs that need review.",
              )}
            </div>
          </div>
        </div>
        <button
          type="button"
          onClick={load}
          disabled={loading}
          className="border-border hover:bg-surface-hover flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption disabled:opacity-50"
          data-testid="asset-executions-refresh"
        >
          <IconRefresh size={10} className={loading ? "animate-spin" : ""} />
          {i18nRich("Refresh")}
        </button>
      </div>
      {error && (
        <div className="border-destructive/30 bg-destructive/10 text-destructive mb-2 rounded border px-2 py-1 text-caption">
          {error}
        </div>
      )}
      {loading && !data ? (
        <div className="text-muted-foreground flex items-center gap-2 text-caption">
          <IconLoader2 className="h-3 w-3 animate-spin" />
          {i18nRich("Loading queue…")}
        </div>
      ) : rows.length === 0 ? (
        <div className="text-muted-foreground text-caption">
          {i18nT("No queued, running, cancelled, or failed graph executions.")}
        </div>
      ) : (
        <div className="space-y-1" data-testid="asset-executions-list">
          {rows.map((row) => {
            const isDeadLettered = row.dead_lettered_at !== null;
            const diagnosis = explainExecutionError(row.last_error);
            return (
              <div
                key={row.id}
                className="border-border flex flex-wrap items-start justify-between gap-2 rounded border px-2 py-1.5"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex min-w-0 items-center gap-1">
                    <span className="text-foreground truncate text-xs font-medium">
                      {formatAssetKey(row.asset_key)}
                    </span>
                    <span
                      className={`rounded px-1 py-0.5 text-caption ${
                        isDeadLettered
                          ? "bg-rose-500/10 text-rose-400"
                          : "bg-amber-500/10 text-amber-400"
                      }`}
                    >
                      {row.status === "running"
                        ? i18nT("Running")
                        : row.status === "cancelled"
                          ? i18nT("Cancelled")
                          : isDeadLettered ? i18nT("stopped") : i18nT("will retry")}
                    </span>
                  </div>
                  <div className="text-muted-foreground text-caption">
                    {i18nRich("{value0} · attempt {value1} of {value2}", {
                      value0: formatPartitionLabel(row.partition_key),
                      value1: row.attempts,
                      value2: row.max_attempts,
                    })}
                  </div>
                  {diagnosis && (
                    <div className="text-foreground mt-0.5 text-caption">
                      {diagnosis}
                    </div>
                  )}
                  {row.last_error && (
                    <details className="text-muted-foreground mt-1 text-caption">
                      <summary className="cursor-pointer">
                        {i18nT("Technical details")}
                      </summary>
                      <div className="border-border mt-1 max-h-20 overflow-auto rounded border bg-muted/20 p-1 font-mono">
                        {row.last_error}
                      </div>
                    </details>
                  )}
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  <button
                    type="button"
                    onClick={() => cancel(row)}
                    disabled={!row.cancellable || cancelling === row.id}
                    className="border-border hover:bg-surface-hover flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption disabled:opacity-50"
                    data-testid={`asset-execution-cancel-${row.id}`}
                  >
                    {cancelling === row.id ? (
                      <IconLoader2 size={10} className="animate-spin" />
                    ) : null}{" "}
                    {i18nRich("Cancel")}
                  </button>
                  <button
                    type="button"
                    onClick={() => retry(row)}
                    disabled={!row.retryable || retrying === row.id}
                    className="border-border hover:bg-surface-hover flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption disabled:opacity-50"
                    data-testid={`asset-execution-retry-${row.id}`}
                  >
                    {retrying === row.id ? (
                      <IconLoader2 size={10} className="animate-spin" />
                    ) : (
                      <IconPlayerPlay size={10} />
                    )}{" "}
                    {i18nRich("Retry")}
                  </button>
                </div>
              </div>
            );
          })}
          {data?.truncated && (
            <div className="text-muted-foreground text-caption">
              {i18nRich("Showing the first {value0} jobs with issues.", {
                value0: rows.length,
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
