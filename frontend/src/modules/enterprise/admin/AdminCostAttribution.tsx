import { IconChartPie, IconLoader2, IconRefresh } from "@tabler/icons-react";
import { useCallback, useRef, useState } from "react";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";
import { useAdminTenantTarget } from "@/hooks/useAdminTenantTarget";
import { useIsSystemAdmin } from "@/hooks/useIsSystemAdmin";
import { tenantPathSegment } from "./tenantMeteringPaths";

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

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

export function AdminCostAttribution() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const systemAdmin = useIsSystemAdmin();
  const {
    tenants,
    tenantId,
    setTenantId,
    error: tenantsError,
  } = useAdminTenantTarget(null);
  const [since, setSince] = useState(() => {
    const d = new Date();
    d.setDate(1);
    return d.toISOString().slice(0, 10);
  });
  const [until, setUntil] = useState(() =>
    new Date().toISOString().slice(0, 10),
  );
  const [report, setReport] = useState<CostAttributionRead | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setError] = useState<string | null>(null);
  const error = loadError ?? tenantsError;
  const reqRef = useRef(0);

  const load = useCallback(async () => {
    if (!tenantId) return;
    if (!ISO_DATE.test(since) || !ISO_DATE.test(until)) {
      setError(defineSourceText("Invalid date range"));
      return;
    }
    const req = ++reqRef.current;
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({ since, until });
      const data = await apiFetch<CostAttributionRead>(
        `${tenantPathSegment("/admin/cost-attribution", systemAdmin, tenantId)}?${params}`,
      );
      if (req !== reqRef.current) return;
      setReport(data);
    } catch (e: unknown) {
      if (req !== reqRef.current) return;
      setError(
        e instanceof Error
          ? e.message
          : defineSourceText("Failed to load report"),
      );
    } finally {
      if (req === reqRef.current) setLoading(false);
    }
  }, [tenantId, since, until, systemAdmin]);

  // Group rows by project for display
  const byProject = report
    ? report.rows.reduce(
        (acc, row) => {
          const key = row.project_id;
          if (!acc[key])
            acc[key] = { project_name: row.project_name, rows: [] };
          acc[key].rows.push(row);
          return acc;
        },
        {} as Record<string, { project_name: string; rows: ProjectCostRow[] }>,
      )
    : {};

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 px-2 pb-2 pt-2">
        <IconChartPie size={18} className="text-muted-foreground" />
        <h1 className="text-lg font-semibold">{i18nT("Cost Attribution")}</h1>
      </div>
      <Separator />
      {error && (
        <p className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {error}
        </p>
      )}
      <div className="flex-1 space-y-4 overflow-y-auto p-3">
        <div className="rounded border border-border bg-muted/20 p-3">
          <p className="mb-2 text-xs font-medium text-muted-foreground">
            {i18nT("Query")}
          </p>
          <div className="flex flex-wrap items-end gap-2">
            {systemAdmin && tenants.length > 1 && (
              <div className="flex flex-col gap-1">
                <label className="text-xs text-muted-foreground">
                  {i18nT("Tenant")}
                </label>
                <select
                  className="rounded border border-border bg-background px-2 py-1 text-sm"
                  value={tenantId}
                  onChange={(e) => setTenantId(e.target.value)}
                >
                  {tenants.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name}
                    </option>
                  ))}
                </select>
              </div>
            )}
            <div className="flex flex-col gap-1">
              <label className="text-xs text-muted-foreground">
                {i18nT("Since")}
              </label>
              <input
                type="date"
                className="rounded border border-border bg-background px-2 py-1 text-sm"
                value={since}
                onChange={(e) => setSince(e.target.value)}
              />
            </div>
            <div className="flex flex-col gap-1">
              <label className="text-xs text-muted-foreground">
                {i18nT("Until")}
              </label>
              <input
                type="date"
                className="rounded border border-border bg-background px-2 py-1 text-sm"
                value={until}
                onChange={(e) => setUntil(e.target.value)}
              />
            </div>
            <Button size="sm" onClick={load} disabled={loading || !tenantId}>
              {loading ? (
                <IconLoader2 size={14} className="animate-spin" />
              ) : (
                <IconRefresh size={14} />
              )}{" "}
              {i18nRich("Load")}
            </Button>
          </div>
        </div>

        {report && (
          <div className="space-y-4">
            {Object.entries(byProject).map(
              ([projectId, { project_name, rows }]) => (
                <div key={projectId}>
                  <p className="mb-1 font-medium text-sm">{project_name}</p>
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="bg-muted/30 text-left text-xs text-muted-foreground">
                        <th className="px-2 py-1">{i18nT("Metric")}</th>
                        <th className="px-2 py-1">{i18nT("Kind")}</th>
                        <th className="px-2 py-1 text-right">
                          {i18nT("Value")}
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((row, i) => (
                        <tr
                          key={i}
                          className="border-t border-border hover:bg-surface-hover"
                        >
                          <td className="px-2 py-1 font-mono text-xs">
                            {row.metric}
                          </td>
                          <td className="px-2 py-1 text-xs text-muted-foreground">
                            {row.kind}
                          </td>
                          <td className="px-2 py-1 text-right tabular-nums">
                            {row.value.toLocaleString(getActiveLocale())}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ),
            )}
            {Object.keys(byProject).length === 0 && (
              <p className="py-6 text-center text-sm text-muted-foreground">
                {i18nT("No cost data in this period.")}
              </p>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
