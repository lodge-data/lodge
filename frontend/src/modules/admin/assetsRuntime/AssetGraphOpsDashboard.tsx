import {
  IconActivity,
  IconAlertTriangle,
  IconClock,
  IconGitBranch,
  IconLoader2,
  IconRefresh,
  IconRotateClockwise,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { apiFetch } from "@/api/client";
import { formatDateTime, formatDuration } from "./formatters";
import type { AssetGraphOpsDashboardResponse } from "./types";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function AssetGraphOpsDashboard() {
  const { t: i18nT } = useI18n();
  const [data, setData] = useState<AssetGraphOpsDashboardResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await apiFetch<AssetGraphOpsDashboardResponse>(
        "/admin/assets/ops-dashboard",
      );
      setData(response);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Failed to load ops dashboard"),
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const failureCount =
    (data?.queued_execution_count ?? 0) +
    (data?.dead_letter_execution_count ?? 0);
  return (
    <div className="border-border mb-3 rounded border p-3">
      <div className="mb-2 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <IconActivity className="h-4 w-4 text-sky-400" />
          <div>
            <div className="text-foreground text-xs font-semibold">
              {i18nT("Asset graph operations")}
            </div>
            <div className="text-muted-foreground text-caption">
              {i18nT("Lag, failures, backfill coverage, and stale nodes.")}
            </div>
          </div>
        </div>
        <button
          type="button"
          onClick={load}
          disabled={loading}
          className="border-border hover:bg-surface-hover flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption disabled:opacity-50"
          data-testid="asset-ops-dashboard-refresh"
        >
          <IconRefresh size={10} className={loading ? "animate-spin" : ""} />
          {i18nT("Refresh")}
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
          {i18nT("Loading operations…")}
        </div>
      ) : data ? (
        <div
          className="grid gap-2 md:grid-cols-4"
          data-testid="asset-ops-dashboard"
        >
          <OpsMetric
            icon={<IconClock size={14} />}
            label={defineSourceText("Freshness delay")}
            value={formatDuration(data.materialization_lag_seconds)}
            detail={
              data.latest_materialized_at
                ? defineSourceText("Newest computed output: {value0}", { value0: formatDateTime(data.latest_materialized_at) })
                : defineSourceText("No computed outputs recorded yet")
            }
            tone={data.materialization_lag_seconds === null ? "neutral" : "ok"}
          />
          <OpsMetric
            icon={<IconAlertTriangle size={14} />}
            label={defineSourceText("Needs attention")}
            value={String(failureCount)}
            detail={defineSourceText("{value0} stopped · {value1} waiting to retry", { value0: data.dead_letter_execution_count, value1: data.queued_execution_count })}
            tone={failureCount > 0 ? "danger" : "ok"}
          />
          <OpsMetric
            icon={<IconRotateClockwise size={14} />}
            label={defineSourceText("Can rebuild history")}
            value={String(data.backfill_capable_asset_count)}
            detail={defineSourceText("{value0} stored partitions available", { value0: data.dynamic_partition_key_count })}
            tone="neutral"
          />
          <OpsMetric
            icon={<IconGitBranch size={14} />}
            label={defineSourceText("Outdated outputs")}
            value={String(data.stale_node_count)}
            detail={defineSourceText("{value0} compute assets · {value1} dependencies", { value0: data.asset_count, value1: data.dependency_edge_count })}
            tone={data.stale_node_count > 0 ? "warning" : "ok"}
          />
        </div>
      ) : null}
    </div>
  );
}

function OpsMetric({
  icon,
  label,
  value,
  detail,
}: {
  icon: ReactNode;
  label: string;
  value: string;
  detail: string;
  tone: "ok" | "warning" | "danger" | "neutral";
}) {
  return (
    <div className="min-w-0 border-l border-border/80 px-3 py-1">
      <div className="mb-0.5 flex items-center gap-1 text-caption font-medium uppercase tracking-wide text-muted-foreground">
        <span>{icon}</span>
        {label}
      </div>
      <div className="truncate text-sm font-semibold leading-5 text-foreground">
        {value}
      </div>
      <div className="truncate text-caption text-muted-foreground">{detail}</div>
    </div>
  );
}
