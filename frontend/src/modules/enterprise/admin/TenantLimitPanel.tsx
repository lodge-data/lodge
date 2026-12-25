import type { LocalizedText } from "@/lib/i18n";
import { IconLoader2, IconPlus, IconTrash } from "@tabler/icons-react";
import { useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useConfirm } from "@/providers/ConfirmProvider";
import { defineText, localizeText, useI18n, getActiveLocale } from "@/lib/i18n";

interface TenantQuota {
  id: string;
  tenant_id: string;
  metric: string;
  limit_value: number;
  period: string;
  enabled: boolean;
}

interface TenantQuotaStatus {
  quota: TenantQuota;
  used: number;
  exceeded: boolean;
  remaining: number;
}

const METRICS = [
  "api_calls",
  "storage_bytes",
  "database_bytes",
  "llm_tokens_input",
  "llm_tokens_output",
  "compute_ms",
];

const PERIODS = ["monthly", "daily", "hourly", "total"];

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

function usagePercent(used: number, limit: number): number {
  if (limit <= 0) return 0;
  return Math.min(100, (used / limit) * 100);
}

export function TenantLimitPanel({
  tenantId,
  quotas,
  onChanged,
  readOnly = false,
}: {
  tenantId: string;
  quotas: TenantQuotaStatus[];
  onChanged: () => Promise<void> | void;
  /** Tenant callers see their limits; only a system admin may change them. */
  readOnly?: boolean;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [metric, setMetric] = useState(METRICS[0]);
  const [period, setPeriod] = useState(PERIODS[0]);
  const [limitValue, setLimitValue] = useState("1000");
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState<string | null>(null);

  async function addLimit(event: React.FormEvent) {
    event.preventDefault();
    const parsedLimit = Number.parseInt(limitValue, 10);
    if (!tenantId) {
      toast.error(i18nT("Select a tenant first"));
      return;
    }
    if (!Number.isFinite(parsedLimit) || parsedLimit <= 0) {
      toast.error(i18nT("Enter a positive limit"));
      return;
    }
    setSaving(true);
    try {
      await apiFetch("/admin/tenant-quotas", {
        method: "POST",
        body: JSON.stringify({
          tenant_id: tenantId,
          metric,
          period,
          limit_value: parsedLimit,
          enabled: true,
        }),
      });
      toast.success(i18nT("Tenant limit added"));
      await onChanged();
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : i18nT("Failed to add limit"),
      );
    } finally {
      setSaving(false);
    }
  }

  async function deleteLimit(status: TenantQuotaStatus) {
    const ok = await confirm({
      title: i18nT("Delete tenant limit"),
      description: defineText("Remove the {value0} {value1} limit?", {
        value0: metricLabel(status.quota.metric),
        value1: status.quota.period,
      }),
      confirmLabel: i18nT("Delete"),
    });
    if (!ok) return;
    setDeleting(status.quota.id);
    try {
      await apiFetch(`/admin/tenant-quotas/${status.quota.id}`, {
        method: "DELETE",
      });
      toast.success(i18nT("Tenant limit deleted"));
      await onChanged();
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : i18nT("Delete failed"),
      );
    } finally {
      setDeleting(null);
    }
  }

  return (
    <section className="space-y-3">
      <div>
        <h2 className="text-sm font-semibold">{i18nT("Tenant limits")}</h2>
        <p className="text-xs text-muted-foreground">
          {readOnly
            ? i18nT(
                "Hard caps on this tenant’s requests, storage, tokens, and compute usage. Your operator sets them.",
              )
            : i18nT(
                "Set hard caps for this tenant’s requests, storage, tokens, or compute usage.",
              )}
        </p>
      </div>

      {!readOnly && (
        <form
          onSubmit={addLimit}
          className="grid gap-2 rounded border bg-muted/20 p-3 md:grid-cols-[minmax(180px,1fr)_130px_150px_auto]"
        >
          <select
            aria-label={i18nT("Limit metric")}
            className="rounded border border-border bg-background px-2 py-1.5 text-sm"
            value={metric}
            onChange={(event) => setMetric(event.target.value)}
          >
            {METRICS.map((value) => (
              <option key={value} value={value}>
                {metricLabel(value)}
              </option>
            ))}
          </select>
          <select
            aria-label={i18nT("Limit period")}
            className="rounded border border-border bg-background px-2 py-1.5 text-sm"
            value={period}
            onChange={(event) => setPeriod(event.target.value)}
          >
            {PERIODS.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
          <Input
            aria-label={i18nT("Limit value")}
            inputMode="numeric"
            min={1}
            type="number"
            value={limitValue}
            onChange={(event) => setLimitValue(event.target.value)}
          />
          <Button type="submit" disabled={saving || !tenantId}>
            {saving ? (
              <IconLoader2 size={14} className="animate-spin" />
            ) : (
              <IconPlus size={14} />
            )}{" "}
            {i18nRich("Add limit")}
          </Button>
        </form>
      )}

      {quotas.length === 0 ? (
        <div className="rounded border border-dashed p-4 text-sm text-muted-foreground">
          {i18nT("No limits are set for this tenant yet.")}
        </div>
      ) : (
        <div className="space-y-2">
          {quotas.map((status) => {
            const pct = usagePercent(status.used, status.quota.limit_value);
            return (
              <div key={status.quota.id} className="rounded border p-3">
                <div className="flex items-center justify-between gap-3 text-sm">
                  <span className="font-medium">
                    {metricLabel(status.quota.metric)}
                  </span>
                  <div className="flex items-center gap-2">
                    <span
                      className={
                        status.exceeded
                          ? "text-xs font-medium text-destructive"
                          : "text-xs text-muted-foreground"
                      }
                    >
                      {status.exceeded
                        ? i18nT("Over limit")
                        : status.quota.period}
                    </span>
                    {!readOnly && (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="h-7 px-2 text-destructive hover:bg-destructive/10"
                        onClick={() => deleteLimit(status)}
                        disabled={deleting === status.quota.id}
                      >
                        {deleting === status.quota.id ? (
                          <IconLoader2 size={14} className="animate-spin" />
                        ) : (
                          <IconTrash size={14} />
                        )}{" "}
                        {i18nT("{value0} Delete", { value0: " " })}
                      </Button>
                    )}
                  </div>
                </div>
                <div className="mt-2 flex items-center gap-2">
                  <div className="h-1.5 flex-1 overflow-hidden rounded bg-muted">
                    <div
                      className={[
                        "h-full rounded",
                        status.exceeded
                          ? "bg-destructive"
                          : pct >= 80
                            ? "bg-amber-500"
                            : "bg-emerald-500",
                      ].join(" ")}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                  <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
                    {formatMetricValue(status.quota.metric, status.used)} /{" "}
                    {formatMetricValue(
                      status.quota.metric,
                      status.quota.limit_value,
                    )}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
