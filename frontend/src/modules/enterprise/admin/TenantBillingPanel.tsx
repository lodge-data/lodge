import { IconExternalLink, IconLoader2 } from "@tabler/icons-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch } from "@/api/client";
import { extractErrorMessage } from "@/api/response";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { BillingStatus } from "@/components/layout/billingStatus";
import { growthTrial } from "@/components/layout/growthTrial";
import {
  defineSourceText,
  localizeText,
  defineText,
  useI18n,
  type LocalizedText,
} from "@/lib/i18n";
import { RESOURCE_METRICS } from "./resourceMetrics";
import { TenantPlanCard, type PlanSummary } from "./TenantPlanCard";
import {
  TenantPlanLimits,
  type AllowanceMeter,
  type PlanLimits,
} from "./TenantPlanLimits";

interface UsageLine {
  metric: string;
  unit: string;
  included_units: number;
  used_units: number | null;
  overage_units: number;
  overage_usd_per_unit: number | null;
  amount_microusd: number;
}

interface BillingSummary extends BillingStatus, PlanSummary {
  plan: PlanSummary["plan"];
  billing_state: BillingStatus["billing_state"];
  period_start: string;
  period_end: string;
  spend_cap_usd: string | null;
  month_to_date_microusd: number;
  estimated_total_microusd: number;
  carried_microusd: number;
  usage: UsageLine[];
  limits: PlanLimits;
}

interface Invoice {
  id: string;
  period_start: string;
  period_end: string;
  total_microusd: number;
  payment_status: "none" | "deferred" | "open" | "paid" | "failed" | "void";
  hosted_invoice_url: string | null;
  paid_at: string | null;
  finalized_at: string | null;
}

const PAYMENT_LABELS: Record<Invoice["payment_status"], LocalizedText> = {
  none: defineText("Nothing to charge"),
  deferred: defineText("Carried to next month"),
  open: defineText("Charging"),
  paid: defineText("Paid"),
  failed: defineText("Payment failed"),
  void: defineText("Void"),
};

/** Stripe Checkout returns an upgrade here with `?upgrade=done`. */
const UPGRADE_DONE_PARAM = "upgrade";
/** How often, and how many times, the page rereads the plan while Stripe's
 *  confirmation of an upgrade is on its way. */
const UPGRADE_CHECK_MS = 3_000;
const UPGRADE_CHECKS = 20;

function returnedFromUpgrade(): boolean {
  if (typeof window === "undefined") return false;
  return (
    new URLSearchParams(window.location.search).get(UPGRADE_DONE_PARAM) ===
    "done"
  );
}

/** Drop `?upgrade=done` so a reload does not announce the upgrade again. */
function forgetUpgradeReturn(): void {
  const url = new URL(window.location.href);
  url.searchParams.delete(UPGRADE_DONE_PARAM);
  window.history.replaceState(
    window.history.state,
    "",
    url.pathname + url.search + url.hash,
  );
}

/** The organization's own plan, month so far, spend cap, invoices and card. */
export function TenantBillingPanel() {
  const { t: i18nT, formatNumber, formatDateTime } = useI18n();
  const usd = (microusd: number) =>
    formatNumber(microusd / 1_000_000, { style: "currency", currency: "USD" });
  const units = (value: number | null, unit: string) =>
    value === null
      ? "-"
      : `${formatNumber(value, { maximumFractionDigits: 2 })} ${unit}`;
  const billingMonth = (periodStart: string) =>
    formatDateTime(periodStart, {
      month: "long",
      year: "numeric",
      timeZone: "UTC",
    });
  // Billing dates are days: the hour Stripe stamps on them only adds noise.
  const day = (value: string) => formatDateTime(value, { dateStyle: "medium" });
  const metricName = (metric: string) => {
    const resource = RESOURCE_METRICS.find((item) => item.metric === metric);
    return resource
      ? localizeText(resource.label)
      : metric.replaceAll("_", " ");
  };
  const [summary, setSummary] = useState<BillingSummary | null>(null);
  const [invoices, setInvoices] = useState<Invoice[]>([]);
  const [capDraft, setCapDraft] = useState("");
  const [busy, setBusy] = useState<"load" | "cap" | "portal" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [upgradeReturned] = useState(returnedFromUpgrade());
  const [upgradeChecks, setUpgradeChecks] = useState(0);
  const reqRef = useRef(0);

  const apply = useCallback((next: BillingSummary) => {
    setSummary(next);
    setCapDraft(next.spend_cap_usd ?? "");
  }, []);

  const load = useCallback(async () => {
    const req = ++reqRef.current;
    setBusy("load");
    setError(null);
    try {
      const [s, i] = await Promise.all([
        apiFetch<BillingSummary>("/billing/self"),
        apiFetch<Invoice[]>("/billing/self/invoices"),
      ]);
      if (req !== reqRef.current) return;
      apply(s);
      setInvoices(i);
    } catch (e: unknown) {
      if (req !== reqRef.current) return;
      setError(
        extractErrorMessage(e, defineSourceText("Failed to load billing")),
      );
    } finally {
      if (req === reqRef.current) setBusy(null);
    }
  }, [apply]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (upgradeReturned) forgetUpgradeReturn();
  }, [upgradeReturned]);

  // Free and the Growth trial have no subscription. Stripe confirms an
  // upgrade's payment to Lodge on its own schedule, usually within seconds
  // of the return, so reread the plan until it is neither.
  const unpaid =
    summary !== null &&
    (summary.plan === "free" || growthTrial(summary) !== null);
  const awaitingUpgrade =
    upgradeReturned && unpaid && upgradeChecks < UPGRADE_CHECKS;
  useEffect(() => {
    if (!awaitingUpgrade) return;
    const timer = setTimeout(() => {
      setUpgradeChecks((count) => count + 1);
      void load();
    }, UPGRADE_CHECK_MS);
    return () => clearTimeout(timer);
  }, [awaitingUpgrade, upgradeChecks, load]);

  const capValue = capDraft.trim();
  const capInvalid = capValue !== "" && !/^\d{1,7}(\.\d{1,2})?$/.test(capValue);
  const capUnchanged = capValue === (summary?.spend_cap_usd ?? "");

  const saveCap = async () => {
    setBusy("cap");
    setError(null);
    try {
      apply(
        await apiFetch<BillingSummary>("/billing/self/spend-cap", {
          method: "PUT",
          body: JSON.stringify({
            spend_cap_usd: capValue === "" ? null : capValue,
          }),
        }),
      );
    } catch (e: unknown) {
      setError(
        extractErrorMessage(
          e,
          defineSourceText("Failed to save the spend cap"),
        ),
      );
    } finally {
      setBusy(null);
    }
  };

  const openPortal = async () => {
    setBusy("portal");
    setError(null);
    try {
      const { url } = await apiFetch<{ url: string }>("/billing/self/portal", {
        method: "POST",
      });
      window.location.assign(url);
    } catch (e: unknown) {
      setError(
        extractErrorMessage(
          e,
          defineSourceText("Failed to open the payment page"),
        ),
      );
      setBusy(null);
    }
  };

  const errorNote = error && (
    <p className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
      {error}
    </p>
  );

  if (!summary) {
    return (
      <section className="space-y-2">
        <h2 className="text-sm font-semibold">{i18nT("This month")}</h2>
        {errorNote || (
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            <IconLoader2 size={14} className="animate-spin" />
            {i18nT("Loading billing")}
          </div>
        )}
      </section>
    );
  }

  // Free and the Growth trial have hard allowances and are never billed, so
  // the page shows meters and no spend, overage or empty invoice list.
  const allowanceOnly = unpaid;
  const allowances: AllowanceMeter[] = allowanceOnly
    ? summary.usage.map((line) => ({
        key: line.metric,
        label: metricName(line.metric),
        used: line.used_units,
        limit: line.included_units,
        unit: line.unit,
      }))
    : [];
  const upgradedTo = summary.plan_options.find(
    (option) => option.plan === summary.plan,
  );
  let upgradeNote: string | null = null;
  if (upgradeReturned) {
    upgradeNote = !unpaid
      ? i18nT("Thanks for upgrading. Your organization is now on {value0}.", {
          value0: upgradedTo?.name ?? summary.plan,
        })
      : awaitingUpgrade
        ? i18nT(
            "Thanks for upgrading. Lodge is waiting for Stripe to confirm the payment, and the new plan appears here in a moment.",
          )
        : i18nT(
            "Stripe has not confirmed the payment yet. Refresh this page in a few minutes. If the payment went through, the new plan starts as soon as Stripe confirms it.",
          );
  }

  return (
    <section className="space-y-4" aria-label={i18nT("Billing")}>
      {errorNote}

      {upgradeNote && (
        <p
          role="status"
          data-testid="upgrade-done"
          className="flex items-center gap-2 rounded border selection-glass px-3 py-2 text-sm"
        >
          {awaitingUpgrade ? (
            <IconLoader2 size={14} className="animate-spin" />
          ) : null}
          {upgradeNote}
        </p>
      )}

      <TenantPlanCard
        summary={summary}
        onChange={apply}
        onOpenPortal={() => void openPortal()}
        portalBusy={busy === "portal"}
      />

      {summary.plan !== "enterprise" ? (
        <TenantPlanLimits limits={summary.limits} allowances={allowances} />
      ) : null}

      {!allowanceOnly && (
        <>
          <div className="grid gap-3 md:grid-cols-3">
            <div className="rounded border border-border p-3">
              <div className="text-xs text-muted-foreground">
                {i18nT("Usage above the plan, month to date")}
              </div>
              <div className="mt-1 text-2xl font-semibold tabular-nums">
                {usd(summary.month_to_date_microusd)}
              </div>
              <div className="text-xs text-muted-foreground">
                {i18nT("{value0} to {value1}", {
                  value0: day(summary.period_start),
                  value1: day(summary.period_end),
                })}
              </div>
            </div>
            <div className="rounded border border-border p-3">
              <div className="text-xs text-muted-foreground">
                {i18nT("Estimated month total")}
              </div>
              <div className="mt-1 text-2xl font-semibold tabular-nums">
                {usd(summary.estimated_total_microusd)}
              </div>
              <div className="text-xs text-muted-foreground">
                {summary.carried_microusd > 0
                  ? i18nT("Plus {value0} carried from earlier months", {
                      value0: usd(summary.carried_microusd),
                    })
                  : i18nT("If usage keeps its current pace")}
              </div>
            </div>
            {!summary.marketplace && (
              <div className="rounded border border-border p-3">
                <label
                  htmlFor="billing-spend-cap"
                  className="text-xs text-muted-foreground"
                >
                  {i18nT("Monthly spend cap (USD)")}
                </label>
                <div className="mt-1 flex items-center gap-2">
                  <Input
                    id="billing-spend-cap"
                    inputMode="decimal"
                    value={capDraft}
                    placeholder={i18nT("No cap")}
                    aria-invalid={capInvalid}
                    onChange={(e) => setCapDraft(e.target.value)}
                  />
                  <Button
                    size="sm"
                    onClick={saveCap}
                    disabled={capInvalid || capUnchanged || busy !== null}
                  >
                    {busy === "cap" ? (
                      <IconLoader2 size={14} className="animate-spin" />
                    ) : (
                      i18nT("Save")
                    )}
                  </Button>
                </div>
                <div className="mt-1 text-xs text-muted-foreground">
                  {capInvalid
                    ? i18nT(
                        "Enter a dollar amount, or leave it empty for no cap.",
                      )
                    : summary.write_block === "spend_cap_reached"
                      ? i18nT(
                          "The cap is reached and the organization is read-only. Raise it to keep working.",
                        )
                      : i18nT(
                          "When usage above the plan reaches the cap, the organization becomes read-only. The plan fee does not count.",
                        )}
                </div>
              </div>
            )}
          </div>

          <div className="space-y-2">
            <h2 className="text-sm font-semibold">
              {i18nT("Usage against allowances")}
            </h2>
            {summary.usage.length === 0 ? (
              <p className="rounded border border-dashed p-4 text-sm text-muted-foreground">
                {i18nT("This organization has no priced allowances.")}
              </p>
            ) : (
              <table className="w-full text-sm">
                <thead>
                  <tr className="bg-muted/30 text-left text-xs text-muted-foreground">
                    <th className="px-2 py-1">{i18nT("Resource")}</th>
                    <th className="px-2 py-1 text-right">{i18nT("Used")}</th>
                    <th className="px-2 py-1 text-right">
                      {i18nT("Included")}
                    </th>
                    <th className="px-2 py-1 text-right">{i18nT("Overage")}</th>
                    <th className="px-2 py-1 text-right">{i18nT("Amount")}</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.usage.map((line) => (
                    <tr key={line.metric} className="border-t">
                      <td className="px-2 py-1">{metricName(line.metric)}</td>
                      <td className="px-2 py-1 text-right tabular-nums">
                        {units(line.used_units, line.unit)}
                      </td>
                      <td className="px-2 py-1 text-right tabular-nums">
                        {units(line.included_units, line.unit)}
                      </td>
                      <td className="px-2 py-1 text-right tabular-nums">
                        {line.overage_usd_per_unit === null
                          ? units(line.overage_units, line.unit)
                          : i18nT("{value0} at {value1} each", {
                              value0: units(line.overage_units, line.unit),
                              value1: usd(
                                line.overage_usd_per_unit * 1_000_000,
                              ),
                            })}
                      </td>
                      <td className="px-2 py-1 text-right tabular-nums">
                        {usd(line.amount_microusd)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </>
      )}

      {(!allowanceOnly || invoices.length > 0) && (
        <div className="space-y-2">
          <h2 className="text-sm font-semibold">{i18nT("Invoices")}</h2>
          {invoices.length === 0 ? (
            <p className="rounded border border-dashed p-4 text-sm text-muted-foreground">
              {i18nT("No invoices yet. The first one closes at month end.")}
            </p>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="bg-muted/30 text-left text-xs text-muted-foreground">
                  <th className="px-2 py-1">{i18nT("Period")}</th>
                  <th className="px-2 py-1 text-right">{i18nT("Total")}</th>
                  <th className="px-2 py-1">{i18nT("Status")}</th>
                  <th className="px-2 py-1">{i18nT("Invoice")}</th>
                </tr>
              </thead>
              <tbody>
                {invoices.map((invoice) => (
                  <tr key={invoice.id} className="border-t">
                    <td className="px-2 py-1">
                      {billingMonth(invoice.period_start)}
                    </td>
                    <td className="px-2 py-1 text-right tabular-nums">
                      {usd(invoice.total_microusd)}
                    </td>
                    <td
                      className={`px-2 py-1 text-xs ${
                        invoice.payment_status === "failed"
                          ? "text-destructive"
                          : "text-muted-foreground"
                      }`}
                    >
                      {localizeText(PAYMENT_LABELS[invoice.payment_status])}
                    </td>
                    <td className="px-2 py-1">
                      {invoice.hosted_invoice_url ? (
                        <a
                          href={invoice.hosted_invoice_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1 text-xs underline"
                        >
                          {i18nT("View and download")}
                          <IconExternalLink size={12} />
                        </a>
                      ) : (
                        <span className="text-xs text-muted-foreground">-</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
    </section>
  );
}
