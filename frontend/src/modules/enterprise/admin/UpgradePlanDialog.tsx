import { IconLoader2 } from "@tabler/icons-react";
import { useState } from "react";
import { usePlanCheckout } from "@/api/planCheckout";
import { BILLING_PAGE } from "@/api/planRefusal";
import { growthTrial } from "@/components/layout/growthTrial";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { usePolledGet } from "@/hooks/usePolledGet";
import { useI18n } from "@/lib/i18n";
import { paidPlanOptions, type BillingInterval } from "./planOptions";
import type { PlanSummary } from "./TenantPlanCard";
import { TenantPlanOptions } from "./TenantPlanOptions";

/**
 * The plans side by side, opened in place from the sidebar, a limit notice
 * or the trial reminder. Choosing one goes straight to Stripe Checkout. Only
 * a Free organization or a cardless Growth trial upgrades here: a paid plan
 * changes on Billing & Usage, where the change is confirmed first.
 */
export function UpgradePlanDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { t: i18nT } = useI18n();
  // Mounted the first time the picker is asked for, so this reads the plans
  // once. Choosing one leaves for Stripe, so they never go stale here.
  const { data: summary, error: loadError } = usePolledGet<PlanSummary>(
    "/billing/self",
    null,
  );
  const [interval, setBillingInterval] = useState<BillingInterval>("month");
  const checkout = usePlanCheckout();

  const trial = summary ? growthTrial(summary) : null;
  // The server offers the picker only to Free and the cardless trial; a
  // plan that changed since (or a marketplace one) changes on Billing.
  const upgradesHere =
    summary !== null &&
    summary.marketplace === null &&
    (summary.plan === "free" || trial !== null);

  const description = trial
    ? trial.daysLeft === 0
      ? i18nT(
          "Your Growth trial has ended. Choose a plan, or keep going on Free with nothing lost.",
        )
      : trial.daysLeft === 1
        ? i18nT(
            "Your Growth trial ends in 1 day. Choose a plan to keep its features, or keep going on Free when it ends.",
          )
        : i18nT(
            "Your Growth trial ends in {value0} days. Choose a plan to keep its features, or keep going on Free when it ends.",
            { value0: trial.daysLeft },
          )
    : i18nT(
        "Choosing a plan opens Stripe to pay. The plan starts as soon as the payment goes through.",
      );

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => !checkout.busy && onOpenChange(next)}
    >
      <DialogContent
        // Fits the viewport. On a short screen the plans scroll under a
        // header that stays put, never past the dialog's edge.
        className="flex max-h-[calc(100dvh-2rem)] max-w-5xl flex-col gap-0 p-0"
        data-testid="upgrade-plan-dialog"
      >
        <DialogHeader className="shrink-0 px-6 pb-4 pt-5 pr-12">
          <DialogTitle>{i18nT("Choose a plan")}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>

        <div className="flex min-h-0 flex-col gap-3 overflow-y-auto px-6 pb-5">
          {loadError ? (
            <p role="alert" className="text-sm text-destructive">
              {loadError}
            </p>
          ) : summary === null ? (
            <div className="flex items-center gap-2 py-10 text-sm text-muted-foreground">
              <IconLoader2 className="h-4 w-4 animate-spin" />
              {i18nT("Loading plans")}
            </div>
          ) : upgradesHere ? (
            <TenantPlanOptions
              options={paidPlanOptions(summary.plan_options)}
              current={summary.plan === "free" ? "free" : "growth"}
              currentInterval={summary.billing_interval}
              interval={interval}
              onIntervalChange={setBillingInterval}
              trial={trial !== null}
              changesEnabled={summary.plan_changes_enabled}
              endingSoon={false}
              busy={checkout.busy}
              // Free and the trial only ever open Checkout. A paid plan's
              // switch is confirmed on Billing & Usage.
              onChoose={() => window.location.assign(BILLING_PAGE)}
              onUpgrade={(plan, chosen) => void checkout.upgrade(plan, chosen)}
              compact
            />
          ) : (
            <p className="text-sm text-muted-foreground">
              {i18nT("Your organization already has a plan.")}{" "}
              <a href={BILLING_PAGE} className="font-medium underline">
                {i18nT("Change it in Billing & Usage")}
              </a>
            </p>
          )}

          {checkout.error ? (
            <p role="alert" className="text-sm text-destructive">
              {checkout.error}
            </p>
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  );
}
