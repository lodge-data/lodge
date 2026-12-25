import {
  IconActivity,
  IconAlertTriangle,
  IconClock,
  IconFolder,
  IconHeartbeat,
  IconPlayerPlay,
  IconRefresh,
  IconX,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { apiFetch } from "@/api/client";
import {
  DataTable,
  type DataTableColumn,
  type DataTableSortDirection,
} from "@/components/admin/DataTable";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { formatNumber } from "@/lib/format";
import { cn } from "@/lib/utils";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";

import { AdminAssetHealthExceptions } from "./AdminAssetHealthExceptions";
import type {
  AssetHealthExceptionAssetRow,
  AssetHealthExceptionAssetsResponse,
  AssetHealthComputeRun,
  AssetHealthRunResponse,
  AssetHealthSummaryResponse,
  AssetHealthSummaryRow,
} from "./assetHealthTypes";
import { defineSourceText, sourceText, useI18n } from "@/lib/i18n";

type SortKey =
  | "attention"
  | "project"
  | "kind"
  | "coverage"
  | "empty"
  | "isolated"
  | "unknown"
  | "total";
type AssetHealthView = "summary" | "exceptions";

export function AdminAssetHealth() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  // Compute runs are deployment-wide, so their status and controls belong to
  // system admins; a tenant caller sees only their own tenant's health.
  const { systemAdmin, canOpen } = useAdminCan();
  const canOpenScheduledTasks = canOpen("/admin/scheduled-tasks");
  const [rows, setRows] = useState<AssetHealthSummaryRow[]>([]);
  const [exceptionRows, setExceptionRows] = useState<
    AssetHealthExceptionAssetRow[]
  >([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [exceptionError, setExceptionError] = useState<string | null>(null);
  const [latestRun, setLatestRun] = useState<AssetHealthComputeRun | null>(
    null,
  );
  const [queueingRun, setQueueingRun] = useState(false);
  const [cancellingRun, setCancellingRun] = useState(false);
  const [search, setSearch] = useState("");
  const [activeView, setActiveView] = useState<AssetHealthView>("summary");
  const [sort, setSort] = useState<{
    key: SortKey;
    direction: DataTableSortDirection;
  }>({ key: "attention", direction: "desc" });

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    setExceptionError(null);
    try {
      const [summaryResult, exceptionResult, runResult] =
        await Promise.allSettled([
          apiFetchWithTimeout<AssetHealthSummaryResponse>(
            "/admin/asset-health",
          ),
          apiFetchWithTimeout<AssetHealthExceptionAssetsResponse>(
            "/admin/asset-health/exceptions",
            8000,
          ),
          systemAdmin
            ? apiFetchWithTimeout<AssetHealthRunResponse>(
                "/admin/asset-health/compute-runs/latest",
                8000,
              )
            : Promise.resolve<AssetHealthRunResponse>({ run: null }),
        ]);

      if (summaryResult.status === "rejected") {
        throw summaryResult.reason;
      }
      setRows(summaryResult.value.rows);

      if (exceptionResult.status === "fulfilled") {
        setExceptionRows(exceptionResult.value.rows);
      } else {
        setExceptionRows([]);
        setExceptionError(
          errorMessage(
            exceptionResult.reason,
            "Failed to load exception assets",
          ),
        );
      }
      if (runResult.status === "fulfilled") {
        setLatestRun(runResult.value.run);
      }
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load health"),
      );
    } finally {
      setLoading(false);
    }
  }, [systemAdmin]);

  useEffect(() => {
    load();
  }, [load]);

  const queueHealthCompute = useCallback(async () => {
    setQueueingRun(true);
    setError(null);
    try {
      const run = await apiFetch<AssetHealthComputeRun>(
        "/admin/asset-health/compute-runs",
        { method: "POST" },
      );
      setLatestRun(run);
      await load();
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to queue health compute"),
      );
    } finally {
      setQueueingRun(false);
    }
  }, [load]);

  const cancelHealthCompute = useCallback(async () => {
    if (!latestRun || !isActiveRun(latestRun)) return;
    setCancellingRun(true);
    setError(null);
    try {
      const run = await apiFetch<AssetHealthComputeRun>(
        `/admin/asset-health/compute-runs/${latestRun.id}/cancel`,
        { method: "POST" },
      );
      setLatestRun(run);
      await load();
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to cancel health compute"),
      );
    } finally {
      setCancellingRun(false);
    }
  }, [latestRun, load]);

  const totals = useMemo(() => summarizeRows(rows), [rows]);

  const filteredRows = useMemo(() => {
    const needle = search.trim().toLowerCase();
    const filtered = rows.filter((row) => {
      if (!needle) return true;
      const kindMeta = getAssetKindMeta(row.kind);
      return [
        row.project_name ?? "",
        row.project_id,
        row.kind,
        kindMeta.displayName,
        row.empty > 0 ? "empty zero size blank" : "",
        row.isolated > 0 ? "no lineage yet disconnected independent" : "",
        row.unknown > 0 ? "unknown stale not computed attention" : "",
      ]
        .join(" ")
        .toLowerCase()
        .includes(needle);
    });
    return [...filtered].sort((a, b) =>
      compareRows(a, b, sort.key, sort.direction),
    );
  }, [rows, search, sort]);

  const columns = useMemo<DataTableColumn<AssetHealthSummaryRow>[]>(
    () => [
      {
        key: "attention",
        header: defineSourceText("Compute status"),
        sortable: true,
        cell: (row) => {
          const attention = attentionCount(row);
          return (
            <div className="min-w-32">
              <div
                className={cn(
                  "inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-caption font-medium",
                  attention > 0
                    ? "bg-amber-500/10 text-amber-700 dark:text-amber-200"
                    : "bg-emerald-500/10 text-emerald-700 dark:text-emerald-200",
                )}
              >
                {attention > 0 ? (
                  <IconAlertTriangle className="h-3 w-3" />
                ) : (
                  <IconHeartbeat className="h-3 w-3" />
                )}
                {attention > 0
                  ? i18nT("{value0} not computed", {
                      value0: formatNumber(attention),
                    })
                  : i18nT("Computed")}
              </div>
              {attention > 0 && (
                <div className="mt-1 text-caption text-muted-foreground">
                  {i18nT("Waiting on the health worker")}
                </div>
              )}
            </div>
          );
        },
      },
      {
        key: "project",
        header: defineSourceText("Project"),
        sortable: true,
        cell: (row) => (
          <div className="min-w-0">
            <Link
              to={`/projects/${row.project_id}/workspace`}
              className="truncate font-medium text-foreground hover:underline"
              title={row.project_name ?? row.project_id}
            >
              {row.project_name || i18nT("Unknown project")}
            </Link>
            <div className="mt-0.5 font-mono text-caption text-muted-foreground">
              {row.project_id.slice(0, 8)}
            </div>
          </div>
        ),
      },
      {
        key: "kind",
        header: defineSourceText("Asset type"),
        sortable: true,
        cell: (row) => {
          const meta = getAssetKindMeta(row.kind);
          const Icon = meta.Icon;
          return (
            <div className="inline-flex items-center gap-1.5">
              <Icon className="h-3.5 w-3.5 text-muted-foreground" />
              <span>{i18nT(meta.displayName)}</span>
            </div>
          );
        },
      },
      {
        key: "coverage",
        header: defineSourceText("Lineage coverage"),
        sortable: true,
        align: "right",
        cell: (row) => (
          <div className="text-right">
            <div className="font-medium">
              {formatPercent(coverageRatio(row))}
            </div>
            <div className="text-caption text-muted-foreground">
              {i18nT("{value0} of {value1} known", {
                value0: formatNumber(knownCount(row)),
                value1: formatNumber(row.total),
              })}
            </div>
          </div>
        ),
      },
      {
        key: "empty",
        header: defineSourceText("Empty assets"),
        sortable: true,
        align: "right",
        cell: (row) => <CountCell value={row.empty} tone="warning" />,
      },
      {
        key: "isolated",
        header: defineSourceText("No lineage yet"),
        sortable: true,
        align: "right",
        cell: (row) => <CountCell value={row.isolated} tone="muted" />,
      },
      {
        key: "unknown",
        header: defineSourceText("Not computed"),
        sortable: true,
        align: "right",
        cell: (row) => <CountCell value={row.unknown} tone="muted" />,
      },
      {
        key: "total",
        header: defineSourceText("Total"),
        sortable: true,
        align: "right",
        cell: (row) => (
          <span className="font-mono">{formatNumber(row.total)}</span>
        ),
      },
    ],
    [i18nT],
  );

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex min-w-0 items-center gap-3">
          <IconHeartbeat className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Asset Health")}
          </h1>
          {i18nRich(
            "<tag0> {value0} assets · {value1} not computed · {value2} empty · {value3} lineage coverage</tag0>",
            {
              value0: formatNumber(totals.assets),
              value1: formatNumber(totals.attention),
              value2: formatNumber(totals.empty),
              value3: formatCoverage(totals),
              tag0: (chunks) => (
                <span className="truncate text-xs text-muted-foreground">
                  {chunks}
                </span>
              ),
            },
          )}
        </div>
        <Button variant="outline" size="sm" onClick={load} disabled={loading}>
          <IconRefresh size={14} className={loading ? "animate-spin" : ""} />
          {i18nRich("Refresh")}
        </Button>
      </div>
      <Separator />

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      <div className="grid gap-2 px-3 pt-3 md:grid-cols-5">
        <SummaryTile
          label={defineSourceText("Answer")}
          value={
            totals.assets === 0
              ? defineSourceText("No health data yet")
              : totals.attention > 0
                ? defineSourceText("{value0} assets need compute", {
                    value0: formatNumber(totals.attention),
                  })
                : defineSourceText("Health compute is current")
          }
          detail={
            totals.assets === 0
              ? systemAdmin
                ? defineSourceText("Run health compute from Scheduled Tasks.")
                : defineSourceText(
                    "Health compute is run by the platform operator.",
                  )
              : totals.attention > 0
                ? systemAdmin
                  ? defineSourceText(
                      "Queue a health compute run to cover these assets.",
                    )
                  : defineSourceText(
                      "These assets are waiting on the platform operator's health compute.",
                    )
                : defineSourceText(
                    "Disconnected assets may still be normal for new or standalone work.",
                  )
          }
          tone={
            totals.attention > 0 || totals.assets === 0 ? "warning" : "success"
          }
        />
        <SummaryTile
          label={defineSourceText("Lineage coverage")}
          value={formatCoverage(totals)}
          detail={defineSourceText("{value0} of {value1} assets computed", {
            value0: formatNumber(totals.known),
            value1: formatNumber(totals.assets),
          })}
        />
        <SummaryTile
          label={defineSourceText("Empty assets")}
          value={formatNumber(totals.empty)}
          detail={defineSourceText("Assets with no measured content yet.")}
          tone={totals.empty > 0 ? "warning" : "neutral"}
        />
        <SummaryTile
          label={defineSourceText("No lineage yet")}
          value={formatNumber(totals.isolated)}
          detail={defineSourceText(
            "Standalone or newly created assets without edges.",
          )}
          tone="neutral"
        />
        <SummaryTile
          label={defineSourceText("Not computed")}
          value={formatNumber(totals.unknown)}
          detail={defineSourceText("Assets waiting on the health worker.")}
          tone={totals.unknown > 0 ? "warning" : "neutral"}
        />
      </div>

      {systemAdmin && (
        <div className="mx-3 mt-2 flex items-center justify-between gap-3 rounded border border-border bg-muted/10 px-3 py-2 text-xs">
          <div className="min-w-0">
            <div className="font-medium text-foreground">
              {latestRun
                ? runStatusLabel(latestRun)
                : i18nT("No health compute run recorded")}
            </div>
            <div className="truncate text-muted-foreground">
              {latestRun
                ? runProgressText(latestRun)
                : i18nT(
                    "Queue a full worker-backed run to compute missing asset health.",
                  )}
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {isActiveRun(latestRun) && (
              <Button
                variant="outline"
                size="sm"
                onClick={cancelHealthCompute}
                disabled={cancellingRun}
              >
                <IconX size={14} />
                {cancellingRun ? i18nT("Cancelling...") : i18nT("Cancel")}
              </Button>
            )}
            <Button
              variant={totals.unknown > 0 ? "default" : "outline"}
              size="sm"
              onClick={queueHealthCompute}
              disabled={queueingRun || isActiveRun(latestRun)}
            >
              <IconPlayerPlay size={14} />
              {queueingRun ? i18nT("Queueing...") : i18nT("Queue compute")}
            </Button>
          </div>
        </div>
      )}

      <div className="flex min-h-0 flex-1 flex-col p-3">
        <div className="mb-2 flex items-center justify-between gap-2">
          <div className="inline-flex rounded border border-border bg-muted/20 p-0.5 text-xs">
            <ViewButton
              active={activeView === "summary"}
              onClick={() => setActiveView("summary")}
            >
              {i18nT("Summary")}
            </ViewButton>
            <ViewButton
              active={activeView === "exceptions"}
              onClick={() => setActiveView("exceptions")}
            >
              {i18nT("Exceptions")}
            </ViewButton>
          </div>
          {canOpenScheduledTasks && (
            <IconAction
              to="/admin/scheduled-tasks"
              label={defineSourceText("Open Scheduled Tasks")}
              icon={<IconClock size={13} />}
            />
          )}
        </div>

        {activeView === "summary" ? (
          <div className="min-h-0 flex-1 overflow-hidden rounded border border-border">
            <DataTable
              columns={columns}
              rows={filteredRows}
              rowKey={(row) => `${row.project_id}:${row.kind}`}
              loading={loading}
              emptyState={
                rows.length === 0
                  ? systemAdmin
                    ? "No health data yet. Queue a health compute run."
                    : "No health data yet."
                  : "No asset health rows match the current search."
              }
              search={{
                value: search,
                onChange: setSearch,
                placeholder: i18nT(
                  "Search projects, asset types, exceptions...",
                ),
              }}
              sort={{
                value: sort,
                onChange: (next) => setSort(next as typeof sort),
              }}
              rowActions={(row) => (
                <>
                  <IconAction
                    to={`/projects/${row.project_id}/workspace`}
                    label={defineSourceText("Open workspace")}
                    icon={<IconFolder size={13} />}
                  />
                  {canOpenScheduledTasks && (
                    <IconAction
                      to="/admin/scheduled-tasks"
                      label={defineSourceText("Run health task")}
                      icon={<IconActivity size={13} />}
                    />
                  )}
                </>
              )}
            />
          </div>
        ) : (
          <div className="min-h-0 flex-1">
            <AdminAssetHealthExceptions
              rows={exceptionRows}
              loading={loading}
              error={exceptionError}
            />
          </div>
        )}
      </div>
    </div>
  );
}

function ViewButton({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "rounded px-2.5 py-1 font-medium text-muted-foreground hover:text-foreground",
        active && "bg-background text-foreground shadow-sm",
      )}
      aria-pressed={active}
    >
      {children}
    </button>
  );
}

async function apiFetchWithTimeout<T>(
  path: string,
  timeoutMs = 10000,
): Promise<T> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await apiFetch<T>(path, { signal: controller.signal });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new Error(
        defineSourceText("Request timed out. The API may still be starting."),
      );
    }
    throw err;
  } finally {
    window.clearTimeout(timer);
  }
}

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error ? err.message : fallback;
}

function CountCell({
  value,
  tone,
}: {
  value: number;
  tone: "warning" | "muted";
}) {
  return (
    <span
      className={cn(
        "font-mono",
        value === 0 && "text-muted-foreground",
        value > 0 && tone === "warning" && "text-amber-700 dark:text-amber-200",
        value > 0 && tone === "muted" && "text-foreground",
      )}
    >
      {formatNumber(value)}
    </span>
  );
}

function SummaryTile({
  label,
  value,
  detail,
}: {
  label: string;
  value: string;
  detail: string;
  tone?: "neutral" | "success" | "warning";
}) {
  return (
    <div className="min-w-0 border-l border-border/80 px-3 py-1">
      <div className="truncate text-caption font-semibold uppercase text-muted-foreground">
        {label}
      </div>
      <div className="mt-0.5 truncate text-sm font-semibold leading-5 text-foreground">
        {value}
      </div>
      <div className="mt-0.5 text-caption text-muted-foreground">{detail}</div>
    </div>
  );
}

function IconAction({
  to,
  label,
  icon,
}: {
  to: string;
  label: string;
  icon: React.ReactNode;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Link
          to={to}
          className="inline-flex h-8 items-center justify-center rounded px-2 text-muted-foreground hover:bg-surface-hover hover:text-foreground"
          aria-label={label}
        >
          {icon}
        </Link>
      </TooltipTrigger>
      <TooltipContent side="bottom" sideOffset={4}>
        {label}
      </TooltipContent>
    </Tooltip>
  );
}

function summarizeRows(rows: AssetHealthSummaryRow[]) {
  const assets = rows.reduce((sum, row) => sum + row.total, 0);
  const isolated = rows.reduce((sum, row) => sum + row.isolated, 0);
  const empty = rows.reduce((sum, row) => sum + row.empty, 0);
  const unknown = rows.reduce((sum, row) => sum + row.unknown, 0);
  const known = rows.reduce((sum, row) => sum + knownCount(row), 0);
  return {
    assets,
    empty,
    isolated,
    unknown,
    known,
    attention: isolated + unknown,
    coverage: assets > 0 ? known / assets : 1,
  };
}

function isActiveRun(run: AssetHealthComputeRun | null): boolean {
  return run !== null && ["queued", "planning", "running"].includes(run.status);
}

function runStatusLabel(run: AssetHealthComputeRun): string {
  if (run.status === "queued") return defineSourceText("Health compute queued");
  if (run.status === "planning")
    return defineSourceText("Health compute planning batches");
  if (run.status === "running")
    return defineSourceText("Health compute running");
  if (run.status === "success")
    return defineSourceText("Health compute complete");
  if (run.status === "failure")
    return defineSourceText("Health compute failed");
  return defineSourceText("Health compute cancelled");
}

function runProgressText(run: AssetHealthComputeRun): string {
  const base =
    run.total_assets > 0
      ? `${formatNumber(run.processed_assets)} of ${formatNumber(run.total_assets)} assets processed`
      : (run.progress_message ?? "Waiting for worker progress.");
  const failures =
    run.failed_assets > 0 ? ` · ${formatNumber(run.failed_assets)} failed` : "";
  return `${base}${failures}`;
}

function attentionCount(row: AssetHealthSummaryRow): number {
  return row.unknown;
}

function knownCount(row: AssetHealthSummaryRow): number {
  return row.source + row.terminal + row.intermediate + row.isolated;
}

function coverageRatio(row: AssetHealthSummaryRow): number {
  return row.total > 0 ? knownCount(row) / row.total : 1;
}

function formatPercent(value: number): string {
  return `${Math.round(value * 100)}%`;
}

function formatCoverage(totals: ReturnType<typeof summarizeRows>): string {
  return totals.assets > 0 ? formatPercent(totals.coverage) : "—";
}

function compareRows(
  a: AssetHealthSummaryRow,
  b: AssetHealthSummaryRow,
  key: SortKey,
  direction: DataTableSortDirection,
): number {
  const dir = direction === "asc" ? 1 : -1;
  if (key === "attention") return (attentionCount(a) - attentionCount(b)) * dir;
  if (key === "coverage") return (coverageRatio(a) - coverageRatio(b)) * dir;
  if (key === "empty") return (a.empty - b.empty) * dir;
  if (key === "isolated") return (a.isolated - b.isolated) * dir;
  if (key === "unknown") return (a.unknown - b.unknown) * dir;
  if (key === "total") return (a.total - b.total) * dir;
  if (key === "kind") {
    return (
      sourceText(getAssetKindMeta(a.kind).displayName).localeCompare(
        sourceText(getAssetKindMeta(b.kind).displayName),
      ) * dir
    );
  }
  return (
    (a.project_name ?? a.project_id).localeCompare(
      b.project_name ?? b.project_id,
    ) * dir
  );
}
