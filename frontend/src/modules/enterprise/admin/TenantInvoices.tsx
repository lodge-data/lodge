import { IconDownload } from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { apiFetch, BASE_URL } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { defineSourceText, localizeText, useI18n } from "@/lib/i18n";
import { useConfirm } from "@/providers/ConfirmProvider";
import { RESOURCE_METRICS } from "./resourceMetrics";

type InvoiceLine =
  | { kind: "subscription"; description: string; amount_microusd: number }
  | {
      kind: "usage";
      metric: string;
      unit: string;
      included_units: number;
      used_units: number | null;
      overage_units: number;
      overage_usd_per_unit: number | null;
      amount_microusd: number;
    }
  | {
      kind: "ai" | "sms";
      metric: string;
      included_microusd: number;
      used_microusd: number;
      overage_microusd: number;
      amount_microusd: number;
    };

interface Invoice {
  id: string | null;
  period_start: string;
  status: "preview" | "draft" | "finalized";
  total_microusd: number;
  lines: InvoiceLine[];
  unsettled: {
    metric: string;
    reason: "unsettled" | "no_samples";
    count?: number;
  }[];
  finalized_at: string | null;
  finalized_by: string | null;
}

function lastMonth() {
  const now = new Date();
  return new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - 1, 1))
    .toISOString()
    .slice(0, 7);
}

/** Monthly invoices for one tenant: the month-to-date preview, drafts for
 *  closed months, and finalization. */
export function TenantInvoices({ tenantId }: { tenantId: string }) {
  const { t: i18nT, formatNumber } = useI18n();
  const confirm = useConfirm();
  const [preview, setPreview] = useState<Invoice | null>(null);
  const [invoices, setInvoices] = useState<Invoice[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [month, setMonth] = useState(lastMonth);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchAll = useCallback(() => {
    const query = `tenant_id=${encodeURIComponent(tenantId)}`;
    return Promise.all([
      apiFetch<Invoice>(`/admin/tenant-invoices/preview?${query}`),
      apiFetch<Invoice[]>(`/admin/tenant-invoices?${query}`),
    ]);
  }, [tenantId]);

  useEffect(() => {
    let cancelled = false;
    setPreview(null);
    setInvoices([]);
    setSelectedId(null);
    setError(null);
    fetchAll()
      .then(([current, stored]) => {
        if (cancelled) return;
        setPreview(current);
        setInvoices(stored);
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        setError(
          e instanceof Error
            ? e.message
            : defineSourceText("Failed to load invoices"),
        );
      });
    return () => {
      cancelled = true;
    };
  }, [fetchAll]);

  const run = async (action: () => Promise<Invoice>) => {
    setBusy(true);
    setError(null);
    try {
      const invoice = await action();
      const [current, stored] = await fetchAll();
      setPreview(current);
      setInvoices(stored);
      setSelectedId(invoice.id);
    } catch (e: unknown) {
      setError(
        e instanceof Error
          ? e.message
          : defineSourceText("Invoice action failed"),
      );
    } finally {
      setBusy(false);
    }
  };

  const generate = () =>
    run(() =>
      apiFetch<Invoice>("/admin/tenant-invoices", {
        method: "POST",
        body: JSON.stringify({ tenant_id: tenantId, period: month }),
      }),
    );

  const finalize = async (invoice: Invoice) => {
    const ok = await confirm({
      title: i18nT("Finalize the {value0} invoice?", {
        value0: invoice.period_start.slice(0, 7),
      }),
      description: i18nT("A finalized invoice can no longer be recomputed."),
      confirmLabel: i18nT("Finalize"),
    });
    if (!ok) return;
    await run(() =>
      apiFetch<Invoice>(`/admin/tenant-invoices/${invoice.id}/finalize`, {
        method: "POST",
      }),
    );
  };

  const money = (microusd: number) =>
    formatNumber(microusd / 1e6, { style: "currency", currency: "USD" });
  const units = (value: number) =>
    formatNumber(value, { maximumFractionDigits: 3 });
  const metricName = (metric: string) => {
    const resource = RESOURCE_METRICS.find((item) => item.metric === metric);
    return resource ? localizeText(resource.label) : i18nT("AI usage");
  };
  const unitName = (metric: string) => {
    const resource = RESOURCE_METRICS.find((item) => item.metric === metric);
    return resource ? localizeText(resource.billingUnit) : "";
  };
  const statusName = (status: Invoice["status"]) =>
    status === "preview"
      ? i18nT("Month to date")
      : status === "draft"
        ? i18nT("Draft")
        : i18nT("Finalized");

  const shown =
    invoices.find((invoice) => invoice.id === selectedId) ?? preview;

  return (
    <section aria-label={i18nT("Invoices")} className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-sm font-medium">{i18nT("Invoices")}</h2>
        <input
          type="month"
          className="ml-auto rounded border border-border bg-background px-2 py-1 text-sm"
          aria-label={i18nT("Invoice month")}
          value={month}
          max={lastMonth()}
          onChange={(event) => setMonth(event.target.value)}
        />
        <Button size="sm" onClick={generate} disabled={busy || !month}>
          {i18nT("Generate draft")}
        </Button>
      </div>
      {error && (
        <p className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {error}
        </p>
      )}
      {invoices.length > 0 && (
        <table className="w-full text-sm">
          <tbody>
            {[preview, ...invoices].map(
              (invoice) =>
                invoice && (
                  <tr
                    key={invoice.id ?? "preview"}
                    className={`border-t border-border ${invoice === shown ? "bg-accent/40" : ""}`}
                  >
                    <td className="py-1">
                      <button
                        type="button"
                        className="hover:underline"
                        onClick={() => setSelectedId(invoice.id)}
                      >
                        {invoice.period_start.slice(0, 7)}
                      </button>
                    </td>
                    <td className="text-xs text-muted-foreground">
                      {statusName(invoice.status)}
                      {invoice.finalized_by && ` · ${invoice.finalized_by}`}
                    </td>
                    <td className="text-right tabular-nums">
                      {money(invoice.total_microusd)}
                    </td>
                    <td className="w-28 text-right">
                      {invoice.status === "draft" && (
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={busy}
                          onClick={() => finalize(invoice)}
                        >
                          {i18nT("Finalize")}
                        </Button>
                      )}
                      {invoice.id && (
                        <Tooltip>
                          <TooltipTrigger asChild>
                            <a
                              className="inline-flex p-1 text-muted-foreground hover:text-foreground"
                              href={`${BASE_URL}/admin/tenant-invoices/${invoice.id}?format=csv`}
                              aria-label={i18nT("Download CSV")}
                              download
                            >
                              <IconDownload size={14} />
                            </a>
                          </TooltipTrigger>
                          <TooltipContent>{i18nT("Download CSV")}</TooltipContent>
                        </Tooltip>
                      )}
                    </td>
                  </tr>
                ),
            )}
          </tbody>
        </table>
      )}
      {shown && (
        <div className="space-y-2">
          {shown.unsettled.map((item) => (
            <p
              key={`${item.metric}:${item.reason}`}
              className="text-xs text-amber-700 dark:text-amber-400"
            >
              {item.reason === "no_samples"
                ? i18nT("{value0}: no storage measurements this month", {
                    value0: metricName(item.metric),
                  })
                : i18nT("{value0}: {value1} requests still settling", {
                    value0: metricName(item.metric),
                    value1: item.count ?? 0,
                  })}
            </p>
          ))}
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-muted-foreground">
                <th className="py-1">
                  {shown.period_start.slice(0, 7)} · {statusName(shown.status)}
                </th>
                <th className="text-right">{i18nT("Included")}</th>
                <th className="text-right">{i18nT("Used")}</th>
                <th className="text-right">{i18nT("Overage")}</th>
                <th className="text-right">{i18nT("Unit price")}</th>
                <th className="text-right">{i18nT("Amount")}</th>
              </tr>
            </thead>
            <tbody className="tabular-nums">
              {shown.lines.map((line) => (
                <tr
                  key={line.kind === "subscription" ? line.kind : line.metric}
                  className="border-t border-border"
                >
                  {line.kind === "subscription" ? (
                    <>
                      <td className="py-1">{i18nT("Monthly subscription")}</td>
                      <td colSpan={4} />
                    </>
                  ) : line.kind === "usage" ? (
                    <>
                      <td className="py-1">
                        {metricName(line.metric)}
                        <span className="ml-1 text-xs text-muted-foreground">
                          {unitName(line.metric)}
                        </span>
                      </td>
                      <td className="text-right">
                        {units(line.included_units)}
                      </td>
                      <td className="text-right">
                        {line.used_units === null
                          ? i18nT("Not measured")
                          : units(line.used_units)}
                      </td>
                      <td className="text-right">
                        {units(line.overage_units)}
                      </td>
                      <td className="text-right">
                        {line.overage_usd_per_unit === null
                          ? i18nT("Hard cap")
                          : money(line.overage_usd_per_unit * 1e6)}
                      </td>
                    </>
                  ) : (
                    <>
                      <td className="py-1">
                        {line.kind === "sms" ? i18nT("Lodge-funded SMS") : i18nT("AI usage")}
                      </td>
                      <td className="text-right">
                        {money(line.included_microusd)}
                      </td>
                      <td className="text-right">
                        {money(line.used_microusd)}
                      </td>
                      <td className="text-right">
                        {money(line.overage_microusd)}
                      </td>
                      <td className="text-right">{i18nT("At cost")}</td>
                    </>
                  )}
                  <td className="text-right">{money(line.amount_microusd)}</td>
                </tr>
              ))}
              <tr className="border-t border-border font-medium">
                <td className="py-1" colSpan={5}>
                  {i18nT("Total")}
                </td>
                <td className="text-right">{money(shown.total_microusd)}</td>
              </tr>
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
