import { IconChartBar, IconLoader2, IconRefresh } from "@tabler/icons-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch } from "@/api/client";
import { formatDateTime } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  defineSourceText,
  localizeText,
  useI18n,
  getActiveLocale,
} from "@/lib/i18n";
import { TenantFundingUsage, type FundingUsage } from "./TenantFundingUsage";
import { TenantInvoices } from "./TenantInvoices";
import { tenantPathSegment } from "./tenantMeteringPaths";
import { useAdminTenantTarget } from "@/hooks/useAdminTenantTarget";
import { useIsSystemAdmin } from "@/hooks/useIsSystemAdmin";
import { RESOURCE_METRICS } from "./resourceMetrics";

interface QuotaStatus {
  limit: number;
  used: number;
  remaining: number;
  exceeded: boolean;
}

interface MetricSnapshot {
  metric: string;
  kind: string;
  period: string;
  value: number;
  quota: QuotaStatus | null;
}

interface TenantUsageDashboardRead {
  ai_funding?: FundingUsage | null;
  resources?: {
    metric: string;
    period: string;
    limit: number | null;
    used: number | null;
    pending: number;
    remaining: number | null;
  }[];
  tenant_id: string;
  period: string;
  sampled_at: string;
  metrics: MetricSnapshot[];
}

const PERIODS = ["monthly", "daily", "hourly", "total"] as const;

function capacityStatus(used: number | null, limit: number | null) {
  if (used === null || limit === null || limit <= 0) return null;
  const ratio = used / limit;
  if (ratio >= 1)
    return {
      label: defineSourceText("Exhausted"),
      className: "text-destructive",
    };
  if (ratio >= 0.95)
    return {
      label: defineSourceText("Critical · 95%"),
      className: "text-destructive",
    };
  if (ratio >= 0.85)
    return {
      label: defineSourceText("High · 85%"),
      className: "text-amber-700 dark:text-amber-400",
    };
  if (ratio >= 0.7)
    return {
      label: defineSourceText("Watch · 70%"),
      className: "text-amber-700 dark:text-amber-400",
    };
  return {
    label: defineSourceText("Healthy"),
    className: "text-muted-foreground",
  };
}

export function AdminTenantUsage() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const systemAdmin = useIsSystemAdmin();
  const {
    tenants,
    tenantId,
    setTenantId,
    error: tenantsError,
  } = useAdminTenantTarget(null);
  const [period, setPeriod] = useState<(typeof PERIODS)[number]>("monthly");
  const [dashboard, setDashboard] = useState<TenantUsageDashboardRead | null>(
    null,
  );
  const [loading, setLoading] = useState(false);
  const [loadError, setError] = useState<string | null>(null);
  const error = loadError ?? tenantsError;
  const requestVersion = useRef(0);

  const load = useCallback(async () => {
    if (!tenantId) return;
    const version = ++requestVersion.current;
    setLoading(true);
    setError(null);
    setDashboard(null);
    try {
      const data = await apiFetch<TenantUsageDashboardRead>(
        `${tenantPathSegment("/admin/tenant-usage", systemAdmin, tenantId)}?period=${period}`,
      );
      if (version === requestVersion.current) setDashboard(data);
    } catch (e: unknown) {
      if (version !== requestVersion.current) return;
      setError(
        e instanceof Error
          ? e.message
          : defineSourceText("Failed to load usage"),
      );
    } finally {
      if (version === requestVersion.current) setLoading(false);
    }
  }, [tenantId, period, systemAdmin]);

  // Auto-load when tenant changes
  useEffect(() => {
    if (tenantId) load();
    return () => {
      requestVersion.current += 1;
    };
  }, [tenantId, load]);

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 px-2 pb-2 pt-2">
        <IconChartBar size={18} className="text-muted-foreground" />
        <h1 className="text-lg font-semibold">{i18nT("Tenant Usage")}</h1>
        <div className="ml-auto">
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="ghost"
                size="sm"
                onClick={load}
                disabled={loading}
                aria-label={i18nT("Refresh usage")}
              >
                <IconRefresh
                  size={14}
                  className={loading ? "animate-spin" : ""}
                />
              </Button>
            </TooltipTrigger>
            <TooltipContent>{i18nT("Refresh usage")}</TooltipContent>
          </Tooltip>
        </div>
      </div>
      <Separator />
      {error && (
        <p className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {error}
        </p>
      )}
      <div className="flex-1 space-y-4 overflow-y-auto p-3">
        <div className="flex flex-wrap items-center gap-2">
          {systemAdmin && tenants.length > 1 && (
            <select
              className="rounded border border-border bg-background px-2 py-1 text-sm"
              value={tenantId}
              aria-label={i18nT("Tenant")}
              onChange={(e) => setTenantId(e.target.value)}
            >
              {tenants.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </select>
          )}
          <select
            className="rounded border border-border bg-background px-2 py-1 text-sm"
            value={period}
            aria-label={i18nT("Usage period")}
            onChange={(e) =>
              setPeriod(e.target.value as (typeof PERIODS)[number])
            }
          >
            {PERIODS.map((p) => (
              <option key={p} value={p}>
                {p.charAt(0).toUpperCase() + p.slice(1)}
              </option>
            ))}
          </select>
        </div>

        {loading && !dashboard && (
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            <IconLoader2 size={14} className="animate-spin" />
            {i18nRich("Loading…")}
          </div>
        )}

        {dashboard && (
          <div>
            {dashboard.ai_funding && (
              <TenantFundingUsage value={dashboard.ai_funding} />
            )}
            {!!dashboard.resources?.length && (
              <table className="mb-3 w-full text-sm">
                <thead>
                  <tr className="text-left text-xs text-muted-foreground">
                    <th>{i18nT("Resource")}</th>
                    <th>{i18nT("Period")}</th>
                    <th>{i18nT("Used")}</th>
                    <th>{i18nT("Pending")}</th>
                    <th>{i18nT("Limit")}</th>
                    <th>{i18nT("Status")}</th>
                  </tr>
                </thead>
                <tbody>
                  {dashboard.resources.map((item) => {
                    const resource = RESOURCE_METRICS.find(
                      (entry) => entry.metric === item.metric,
                    );
                    const unit = resource?.unit ?? 1;
                    const amount = (value: number) =>
                      (value / unit).toLocaleString(getActiveLocale(), {
                        maximumFractionDigits: 9,
                      });
                    const status = capacityStatus(item.used, item.limit);
                    return (
                      <tr
                        key={`${item.metric}:${item.period}`}
                        className="border-t border-border"
                      >
                        <td className="py-1">
                          {resource
                            ? localizeText(resource.label)
                            : item.metric === "storage_bytes"
                              ? i18nT("Blob and warehouse storage")
                              : item.metric === "database_bytes"
                                ? i18nT("PostgreSQL storage")
                                : item.metric.replaceAll("_", " ")}
                        </td>
                        <td>{item.period}</td>
                        <td>
                          {item.used === null
                            ? i18nT("Not measured")
                            : amount(item.used)}
                        </td>
                        <td>{amount(item.pending)}</td>
                        <td>
                          {item.limit === null
                            ? i18nT("Unlimited")
                            : amount(item.limit)}
                        </td>
                        <td
                          className={`text-xs ${status?.className ?? "text-muted-foreground"}`}
                        >
                          {status ? localizeText(status.label) : "—"}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
            <p className="mb-2 text-xs text-muted-foreground">
              {i18nT("Sampled {value0} · {value1} {value2} window", {
                value0: formatDateTime(dashboard.sampled_at),
                value1: " ",
                value2: dashboard.period,
              })}
            </p>
            <table className="w-full text-sm">
              <thead>
                <tr className="bg-muted/30 text-left text-xs text-muted-foreground">
                  <th className="px-2 py-1">{i18nT("Metric")}</th>
                  <th className="px-2 py-1">{i18nT("Kind")}</th>
                  <th className="px-2 py-1 text-right">{i18nT("Value")}</th>
                  <th className="px-2 py-1">{i18nT("Quota")}</th>
                </tr>
              </thead>
              <tbody>
                {dashboard.metrics.map((m, i) => (
                  <tr
                    key={i}
                    className="border-t border-border hover:bg-surface-hover"
                  >
                    <td className="px-2 py-1 font-mono text-xs">{m.metric}</td>
                    <td className="px-2 py-1 text-xs text-muted-foreground">
                      {m.kind}
                    </td>
                    <td className="px-2 py-1 text-right tabular-nums">
                      {m.value.toLocaleString(getActiveLocale())}
                    </td>
                    <td className="px-2 py-1">
                      {m.quota ? (
                        <div className="flex items-center gap-2">
                          <div className="h-1.5 w-20 overflow-hidden rounded-full bg-muted">
                            <div
                              className={`h-full rounded-full ${m.quota.exceeded ? "bg-destructive" : "bg-primary"}`}
                              style={{
                                width: `${Math.min(100, (m.quota.used / m.quota.limit) * 100)}%`,
                              }}
                            />
                          </div>
                          <span
                            className={`text-xs ${m.quota.exceeded ? "text-destructive font-medium" : "text-muted-foreground"}`}
                          >
                            {m.quota.used.toLocaleString(getActiveLocale())} /{" "}
                            {m.quota.limit.toLocaleString(getActiveLocale())}
                          </span>
                        </div>
                      ) : (
                        <span className="text-xs text-muted-foreground">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {systemAdmin && tenantId && <TenantInvoices tenantId={tenantId} />}
      </div>
    </div>
  );
}
