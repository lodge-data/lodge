import type { LocalizedText } from "@/lib/i18n";
import {
  IconChartBar,
  IconCoin,
  IconGauge,
  IconLoader2,
  IconRefresh,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { useAdminTenantTarget } from "@/hooks/useAdminTenantTarget";
import { useIsSystemAdmin } from "@/hooks/useIsSystemAdmin";
import { OrganizationDangerZone } from "@/modules/enterprise/admin/OrganizationDangerZone";
import { OrganizationDataExport } from "@/modules/enterprise/admin/OrganizationDataExport";
import { TenantBillingPanel } from "@/modules/enterprise/admin/TenantBillingPanel";
import { TenantLimitPanel } from "@/modules/enterprise/admin/TenantLimitPanel";
import {
  tenantPathSegment,
  tenantQueryPath,
} from "@/modules/enterprise/admin/tenantMeteringPaths";
import { formatDateTime } from "@/lib/format";
import {
  defineSourceText,
  defineText,
  localizeText,
  useI18n,
  getActiveLocale,
} from "@/lib/i18n";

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

interface UsageDashboard {
  tenant_id: string;
  period: string;
  sampled_at: string;
  metrics: MetricSnapshot[];
}

interface BillingRow {
  metric: string;
  kind: string;
  value: number;
  period_start: string;
  period_end: string;
}

interface BillingReport {
  period_start: string;
  period_end: string;
  row_count: number;
  rows: BillingRow[];
}

interface ProjectCostRow {
  project_id: string;
  project_name: string;
  metric: string;
  kind: string;
  value: number;
}

interface CostAttributionRead {
  tenant_id: string;
  period_start: string;
  period_end: string;
  row_count: number;
  rows: ProjectCostRow[];
}

interface TenantQuota {
  id: string;
  tenant_id: string;
  metric: string;
  limit_value: number;
  period: string;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

interface TenantQuotaStatus {
  quota: TenantQuota;
  used: number;
  exceeded: boolean;
  remaining: number;
}

const METRIC_LABELS: Record<string, LocalizedText> = {
  api_calls: defineText("API requests"),
  compute_ms: defineText("Compute time"),
  llm_tokens_input: defineText("LLM input tokens"),
  llm_tokens_output: defineText("LLM output tokens"),
  storage_bytes: defineText("Storage"),
  database_bytes: defineText("PostgreSQL storage"),
};

function metricLabel(metric: string): string {
  return localizeText(METRIC_LABELS[metric] ?? metric.replaceAll("_", " "));
}

function formatMetricValue(metric: string, value: number): string {
  if (metric === "storage_bytes" || metric === "database_bytes") {
    const units = ["B", "KiB", "MiB", "GiB", "TiB"];
    let next = value;
    let unit = 0;
    while (next >= 1024 && unit < units.length - 1) {
      next /= 1024;
      unit += 1;
    }
    return `${next.toLocaleString(getActiveLocale(), { maximumFractionDigits: unit ? 1 : 0 })} ${units[unit]}`;
  }
  if (metric === "compute_ms") {
    return `${(value / 1000).toLocaleString(getActiveLocale(), { maximumFractionDigits: 1 })} sec`;
  }
  return value.toLocaleString(getActiveLocale());
}

export function AdminTenantSummary() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const systemAdmin = useIsSystemAdmin();
  const {
    tenants,
    tenantId,
    setTenantId,
    error: tenantsError,
  } = useAdminTenantTarget(null);
  const [usage, setUsage] = useState<UsageDashboard | null>(null);
  const [quotas, setQuotas] = useState<TenantQuotaStatus[]>([]);
  const [billing, setBilling] = useState<BillingReport | null>(null);
  const [costs, setCosts] = useState<CostAttributionRead | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const error = loadError ?? tenantsError;
  const reqRef = useRef(0);

  const load = useCallback(async () => {
    if (!tenantId) return;
    const req = ++reqRef.current;
    setLoading(true);
    setLoadError(null);
    try {
      const [u, q, b, c] = await Promise.all([
        apiFetch<UsageDashboard>(
          `${tenantPathSegment("/admin/tenant-usage", systemAdmin, tenantId)}?period=monthly`,
        ),
        apiFetch<TenantQuotaStatus[]>(
          tenantQueryPath("/admin/tenant-quotas", systemAdmin, tenantId),
        ),
        apiFetch<BillingReport>(
          tenantQueryPath("/admin/billing-reports", systemAdmin, tenantId),
        ),
        apiFetch<CostAttributionRead>(
          tenantPathSegment("/admin/cost-attribution", systemAdmin, tenantId),
        ),
      ]);
      if (req !== reqRef.current) return;
      setUsage(u);
      setQuotas(q ?? []);
      setBilling(b);
      setCosts(c);
    } catch (e: unknown) {
      if (req !== reqRef.current) return;
      setLoadError(
        e instanceof Error
          ? e.message
          : defineSourceText("Failed to load billing and usage"),
      );
    } finally {
      if (req === reqRef.current) setLoading(false);
    }
  }, [tenantId, systemAdmin]);

  useEffect(() => {
    if (tenantId) void load();
  }, [tenantId, load]);

  const exceeded = quotas.filter((q) => q.exceeded);
  const approaching = quotas.filter(
    (q) =>
      !q.exceeded &&
      q.quota.limit_value > 0 &&
      q.used / q.quota.limit_value >= 0.8,
  );
  const usageTotal = (usage?.metrics ?? [])
    .filter((m) => m.kind === "counter")
    .reduce((acc, m) => acc + m.value, 0);
  const costsByProject = useMemo(() => {
    return (costs?.rows ?? []).reduce(
      (acc, row) => {
        const entry = acc[row.project_id] ?? {
          projectName: row.project_name,
          total: 0,
          rows: [] as ProjectCostRow[],
        };
        entry.total += row.value;
        entry.rows.push(row);
        acc[row.project_id] = entry;
        return acc;
      },
      {} as Record<
        string,
        { projectName: string; total: number; rows: ProjectCostRow[] }
      >,
    );
  }, [costs]);

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 px-2 pb-2 pt-2">
        <IconCoin size={18} className="text-muted-foreground" />
        <h1 className="text-lg font-semibold">{i18nT("Billing & Usage")}</h1>
        <div className="ml-auto flex items-center gap-2">
          {systemAdmin && (
            <select
              className="rounded border border-border bg-background px-2 py-1 text-sm"
              value={tenantId}
              aria-label={i18nT("Tenant")}
              onChange={(e) => setTenantId(e.target.value)}
              disabled={tenants.length === 0}
            >
              {tenants.length === 0 ? (
                <option value="">{i18nT("No tenants")}</option>
              ) : (
                tenants.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))
              )}
            </select>
          )}
          <Button variant="ghost" size="sm" onClick={load} disabled={loading}>
            <IconRefresh size={14} className={loading ? "animate-spin" : ""} />
          </Button>
        </div>
      </div>
      <Separator />

      {error && (
        <p className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {error}
        </p>
      )}

      <div className="flex-1 space-y-5 overflow-y-auto p-3">
        {systemAdmin && !tenantId && tenants.length === 0 && !error && (
          <p className="rounded border border-dashed p-4 text-sm text-muted-foreground">
            {i18nT(
              "No tenants exist yet. Create a tenant before reviewing billing, usage, and quota status.",
            )}
          </p>
        )}

        {!systemAdmin && !tenantId && (
          <p className="rounded border border-dashed p-4 text-sm text-muted-foreground">
            {i18nT("Your account is not associated with a tenant.")}
          </p>
        )}

        {loading && !usage && (
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            <IconLoader2 size={14} className="animate-spin" />
            {i18nRich("Loading billing and usage…")}
          </div>
        )}

        {/* Operator metering tiles. A tenant's own administrators get the
            plan and month in TenantBillingPanel instead. */}
        {systemAdmin && usage && (
          <div className="grid gap-3 md:grid-cols-3">
            <div
              className={`rounded border p-3 ${
                exceeded.length > 0
                  ? "border-destructive/40 bg-destructive/5"
                  : "border-border"
              }`}
            >
              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                <IconGauge size={14} /> {i18nRich("Tenant limits")}
              </div>
              <div className="mt-1 text-2xl font-semibold">
                {exceeded.length > 0
                  ? i18nT("{value0} over", { value0: exceeded.length })
                  : i18nT("Healthy")}
              </div>
              <div className="text-xs text-muted-foreground">
                {i18nRich("{value0} near limit · {value1} active rules", {
                  value0: approaching.length,
                  value1: quotas.length,
                })}
              </div>
            </div>

            <div className="rounded border border-border p-3">
              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                <IconChartBar size={14} /> {i18nRich("Measured usage")}
              </div>
              <div className="mt-1 text-2xl font-semibold tabular-nums">
                {usageTotal.toLocaleString(getActiveLocale())}
              </div>
              <div className="text-xs text-muted-foreground">
                {i18nRich("events in the current {value0} window", {
                  value0: usage.period,
                })}
              </div>
            </div>

            <div className="rounded border border-border p-3">
              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                <IconCoin size={14} /> {i18nRich("Billable activity")}
              </div>
              <div className="mt-1 text-2xl font-semibold tabular-nums">
                {billing?.row_count ?? 0}
              </div>
              <div className="text-xs text-muted-foreground">
                {billing
                  ? i18nT("{value0} to {value1}", {
                      value0: formatDateTime(billing.period_start),
                      value1: formatDateTime(billing.period_end),
                    })
                  : i18nT("No billing window loaded")}
              </div>
            </div>
          </div>
        )}

        {!systemAdmin && tenantId && <TenantBillingPanel />}

        {!systemAdmin && tenantId && <OrganizationDataExport />}

        <TenantLimitPanel
          tenantId={tenantId}
          quotas={quotas}
          onChanged={load}
          readOnly={!systemAdmin}
        />

        {usage && (
          <section className="space-y-2">
            <h2 className="text-sm font-semibold">
              {i18nT("Usage by metric")}
            </h2>
            <table className="w-full text-sm">
              <thead>
                <tr className="bg-muted/30 text-left text-xs text-muted-foreground">
                  <th className="px-2 py-1">{i18nT("Metric")}</th>
                  <th className="px-2 py-1">{i18nT("Type")}</th>
                  <th className="px-2 py-1 text-right">{i18nT("Value")}</th>
                  <th className="px-2 py-1">{i18nT("Limit")}</th>
                </tr>
              </thead>
              <tbody>
                {usage.metrics.map((m) => (
                  <tr key={`${m.metric}-${m.kind}`} className="border-t">
                    <td className="px-2 py-1">{metricLabel(m.metric)}</td>
                    <td className="px-2 py-1 text-xs text-muted-foreground">
                      {m.kind === "counter"
                        ? i18nT("Counted usage")
                        : i18nT("Current size")}
                    </td>
                    <td className="px-2 py-1 text-right tabular-nums">
                      {formatMetricValue(m.metric, m.value)}
                    </td>
                    <td className="px-2 py-1 text-xs text-muted-foreground">
                      {m.quota
                        ? i18nT("{value0} remaining", {
                            value0: formatMetricValue(
                              m.metric,
                              m.quota.remaining,
                            ),
                          })
                        : i18nT("No limit")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        )}

        <section className="space-y-2">
          <h2 className="text-sm font-semibold">
            {i18nT("Project attribution")}
          </h2>
          {Object.keys(costsByProject).length === 0 ? (
            <p className="rounded border border-dashed p-4 text-sm text-muted-foreground">
              {i18nT(
                "No project-level usage has been recorded for this tenant in the current billing window.",
              )}
            </p>
          ) : (
            <div className="space-y-3">
              {Object.entries(costsByProject).map(
                ([projectId, { projectName, rows }]) => (
                  <div key={projectId} className="rounded border p-3">
                    <div className="mb-2 flex items-center justify-between">
                      <h3 className="text-sm font-medium">{projectName}</h3>
                      <span className="text-xs text-muted-foreground">
                        {i18nRich("{value0} usage rows", {
                          value0: rows.length,
                        })}
                      </span>
                    </div>
                    <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                      {rows.map((row) => (
                        <div
                          key={`${row.project_id}-${row.metric}-${row.kind}`}
                          className="rounded bg-muted/30 px-2 py-1.5"
                        >
                          <div className="text-xs text-muted-foreground">
                            {metricLabel(row.metric)}
                          </div>
                          <div className="text-sm font-medium tabular-nums">
                            {formatMetricValue(row.metric, row.value)}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                ),
              )}
            </div>
          )}
        </section>

        <section className="space-y-2">
          <h2 className="text-sm font-semibold">{i18nT("Billing export")}</h2>
          {!billing || billing.row_count === 0 ? (
            <p className="rounded border border-dashed p-4 text-sm text-muted-foreground">
              {i18nT(
                "No billable tenant activity has been recorded for the current period.",
              )}
            </p>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="bg-muted/30 text-left text-xs text-muted-foreground">
                  <th className="px-2 py-1">{i18nT("Metric")}</th>
                  <th className="px-2 py-1">{i18nT("Type")}</th>
                  <th className="px-2 py-1 text-right">{i18nT("Value")}</th>
                </tr>
              </thead>
              <tbody>
                {billing.rows.map((r) => (
                  <tr key={`${r.metric}-${r.kind}`} className="border-t">
                    <td className="px-2 py-1">{metricLabel(r.metric)}</td>
                    <td className="px-2 py-1 text-xs text-muted-foreground">
                      {r.kind === "counter"
                        ? i18nT("Counted usage")
                        : i18nT("Current size")}
                    </td>
                    <td className="px-2 py-1 text-right tabular-nums">
                      {formatMetricValue(r.metric, r.value)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>

        {!systemAdmin && tenantId && <OrganizationDangerZone />}
      </div>
    </div>
  );
}
