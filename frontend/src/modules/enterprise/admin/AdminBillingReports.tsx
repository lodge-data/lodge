import {
  IconCoin,
  IconDownload,
  IconLoader2,
  IconRefresh,
} from "@tabler/icons-react";
import { useCallback, useRef, useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { useIsSystemAdmin } from "@/hooks/useIsSystemAdmin";
import { formatDateTime } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

interface BillingReportRow {
  tenant_id: string;
  tenant_name: string;
  tenant_slug: string;
  metric: string;
  kind: string;
  value: number;
  period_start: string;
  period_end: string;
}

interface BillingReportRead {
  period_start: string;
  period_end: string;
  row_count: number;
  rows: BillingReportRow[];
}

function isoDateToday() {
  return new Date().toISOString().slice(0, 10);
}

function isoDateStartOfMonth() {
  const d = new Date();
  d.setDate(1);
  return d.toISOString().slice(0, 10);
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

export function AdminBillingReports() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  // An operator reads the cross-tenant report; everyone else reads their own
  // tenant's through /self, which takes no tenant parameter.
  const systemAdmin = useIsSystemAdmin();
  const reportPath = systemAdmin
    ? "/admin/billing-reports"
    : "/admin/billing-reports/self";
  const [since, setSince] = useState(isoDateStartOfMonth());
  const [until, setUntil] = useState(isoDateToday());
  const [report, setReport] = useState<BillingReportRead | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Stale-response guard: only apply results from the most recent request.
  const reqRef = useRef(0);

  const load = useCallback(async () => {
    if (!ISO_DATE.test(since) || !ISO_DATE.test(until)) {
      setError(defineSourceText("Invalid date range"));
      return;
    }
    const req = ++reqRef.current;
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({ since, until });
      const data = await apiFetch<BillingReportRead>(`${reportPath}?${params}`);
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
  }, [since, until, reportPath]);

  async function handleCsvDownload() {
    try {
      const params = new URLSearchParams({ since, until, format: "csv" });
      const res = await fetch(`/api${reportPath}?${params}`, {
        credentials: "include",
      });
      if (!res.ok) throw new Error(res.statusText);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `billing-${since}-${until}.csv`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 100);
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Download failed"));
    }
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 px-2 pb-2 pt-2">
        <IconCoin size={18} className="text-muted-foreground" />
        <h1 className="text-lg font-semibold">{i18nT("Billing Reports")}</h1>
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
            {i18nT("Window")}
          </p>
          <div className="flex flex-wrap items-end gap-2">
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
            <Button size="sm" onClick={load} disabled={loading}>
              {loading ? (
                <IconLoader2 size={14} className="animate-spin" />
              ) : (
                <IconRefresh size={14} />
              )}{" "}
              {i18nRich("Load")}
            </Button>
            {report && (
              <Button variant="outline" size="sm" onClick={handleCsvDownload}>
                <IconDownload size={14} />
                {i18nRich("CSV")}
              </Button>
            )}
          </div>
        </div>

        {report && (
          <div>
            <p className="mb-1 text-xs text-muted-foreground">
              {i18nT(
                "{rowCount, plural, one {# row} other {# rows}} · {start} – {end}",
                {
                  rowCount: report.row_count,
                  start: formatDateTime(report.period_start),
                  end: formatDateTime(report.period_end),
                },
              )}
            </p>
            <table className="w-full text-sm">
              <thead>
                <tr className="bg-muted/30 text-left text-xs text-muted-foreground">
                  <th className="px-2 py-1">{i18nT("Tenant")}</th>
                  <th className="px-2 py-1">{i18nT("Metric")}</th>
                  <th className="px-2 py-1">{i18nT("Kind")}</th>
                  <th className="px-2 py-1 text-right">{i18nT("Value")}</th>
                </tr>
              </thead>
              <tbody>
                {report.rows.map((row, i) => (
                  <tr
                    key={i}
                    className="border-t border-border hover:bg-surface-hover"
                  >
                    <td className="px-2 py-1">
                      <span className="font-medium">{row.tenant_name}</span>{" "}
                      <span className="text-xs text-muted-foreground">
                        {row.tenant_slug}
                      </span>
                    </td>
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
                {report.rows.length === 0 && (
                  <tr>
                    <td
                      colSpan={4}
                      className="py-6 text-center text-sm text-muted-foreground"
                    >
                      {i18nT("No usage recorded in this period.")}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
