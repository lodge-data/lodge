import { IconCreditCard, IconLoader2 } from "@tabler/icons-react";
import { useEffect, useRef, useState } from "react";
import { apiFetch } from "@/api/client";
import { usePlanCheckout } from "@/api/planCheckout";
import { extractErrorMessage } from "@/api/response";
import { growthTrial, trialTitle } from "@/components/layout/growthTrial";
import { Button } from "@/components/ui/button";
import { defineSourceText, useI18n } from "@/lib/i18n";
import {
  WHOLE_USD,
  paidPlanOptions,
  type BillingInterval,
  type PlanKey,
  type PlanOption,
  type SelfServePlanKey,
} from "./planOptions";
import { TenantPlanOptions } from "./TenantPlanOptions";

export interface CardOnFile {
  brand: string | null;
  last4: string;
  exp_month: number | null;
  exp_year: number | null;
}

/** A promotion on the plan's subscription, such as a Lodge Builders code. */
export interface PlanDiscount {
  name: string;
  percent_off: number | null;
  amount_off_usd: number | null;
  /** Null when the discount does not end. */
  ends_at: string | null;
}

/** The plan fields of ``GET /billing/self``. */
export interface PlanSummary {
  billing_state: string;
  plan: SelfServePlanKey | "enterprise";
  billing_interval: BillingInterval | null;
  fee_usd: number | null;
  /** When the cardless Growth trial ends; null outside a trial. */
  trial_ends_at: string | null;
  /** Whole days left in the trial, rounded up; 0 once it has ended. Null
   *  outside a trial. */
  days_left: number | null;
  current_period_end: string | null;
  cancel_at_period_end: boolean;
  canceled_at: string | null;
  data_deleted_after: string | null;
  plan_options: PlanOption[];
  plan_changes_enabled: boolean;
  stripe_billed: boolean;
  /** Set when the plan is bought and billed through a marketplace. */
  marketplace: "microsoft" | null;
  stripe_enabled: boolean;
  has_card: boolean;
  card: CardOnFile | null;
  discount: PlanDiscount | null;
  /** The next plan charge after the discount. */
  next_charge_usd: number | null;
}

/** A plan action waiting for the administrator to confirm it. */
export type PendingPlanAction =
  | { kind: "switch"; plan: PlanKey; interval: BillingInterval }
  | { kind: "cancel" };

type PlanRequest = "switch" | "cancel" | "resume";

const REQUESTS: Record<PlanRequest, { path: string; method: string }> = {
  switch: { path: "/billing/self/plan", method: "PUT" },
  cancel: { path: "/billing/self/plan/cancel", method: "POST" },
  resume: { path: "/billing/self/plan/resume", method: "POST" },
};

/**
 * The organization's plan: one line that says where it stands and what is
 * charged next, the card and invoice link, cancellation, and the plans side
 * by side with one button each. A paid plan change is confirmed in place
 * first. A Free organization, or one on the cardless Growth trial, upgrades
 * through Stripe Checkout, which is its own confirmation.
 */
export function TenantPlanCard<T extends PlanSummary>({
  summary,
  onChange,
  onOpenPortal,
  portalBusy = false,
}: {
  summary: T;
  onChange: (next: T) => void;
  onOpenPortal: () => void;
  portalBusy?: boolean;
}) {
  const { t: i18nT, formatNumber, formatDateTime } = useI18n();
  // Billing dates are days: the hour Stripe stamps on them only adds noise.
  const day = (value: string) => formatDateTime(value, { dateStyle: "medium" });
  const current = summary.plan === "enterprise" ? null : summary.plan;
  const free = current === "free";
  const trial = growthTrial(summary);
  const [interval, setBillingInterval] = useState<BillingInterval>(
    summary.billing_interval ?? "month",
  );
  const [busy, setBusy] = useState<PlanRequest | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState<PendingPlanAction | null>(null);
  const checkout = usePlanCheckout();
  // A plan request or Checkout opening: either holds every plan button.
  const working = busy !== null || checkout.busy;
  const shownError = error ?? checkout.error;
  const confirmRef = useRef<HTMLDivElement>(null);
  const confirmButtonRef = useRef<HTMLButtonElement>(null);

  // The plan buttons sit below the confirm panel, so on a phone it opens off
  // screen. Bring it into view and put focus on its confirm button.
  useEffect(() => {
    if (!pending) return;
    confirmRef.current?.scrollIntoView?.({
      block: "nearest",
      behavior: "smooth",
    });
    confirmButtonRef.current?.focus({ preventScroll: true });
  }, [pending]);

  const dollars = (value: number) => formatNumber(value, WHOLE_USD);
  const canceled = summary.billing_state === "canceled";
  const currentOption = summary.plan_options.find((o) => o.plan === current);
  const nextDate = summary.current_period_end;
  const nextFee = summary.next_charge_usd ?? summary.fee_usd;
  const nextCharge = nextFee !== null ? dollars(nextFee) : null;
  const discount = summary.discount;
  const discountOff = discount
    ? discount.percent_off
      ? i18nT("{value0}% off", { value0: formatNumber(discount.percent_off) })
      : i18nT("{value0} off", { value0: dollars(discount.amount_off_usd ?? 0) })
    : null;
  const discountText = discount
    ? discount.ends_at
      ? i18nT("{value0}: {value1} the plan until {value2}.", {
          value0: discount.name,
          value1: discountOff,
          value2: day(discount.ends_at),
        })
      : i18nT("{value0}: {value1} the plan.", {
          value0: discount.name,
          value1: discountOff,
        })
    : null;

  const run = async (kind: PlanRequest, body?: unknown) => {
    setBusy(kind);
    setError(null);
    try {
      const { path, method } = REQUESTS[kind];
      onChange(
        await apiFetch<T>(path, {
          method,
          ...(body === undefined ? {} : { body: JSON.stringify(body) }),
        }),
      );
      setPending(null);
    } catch (e: unknown) {
      setError(
        extractErrorMessage(
          e,
          kind === "switch"
            ? defineSourceText("Failed to change the plan")
            : kind === "cancel"
              ? defineSourceText("Failed to cancel the plan")
              : defineSourceText("Failed to keep the plan"),
        ),
      );
    } finally {
      setBusy(null);
    }
  };

  const confirmPending = () => {
    if (!pending) return;
    if (pending.kind === "switch") {
      void run("switch", { plan: pending.plan, interval: pending.interval });
    } else {
      void run(pending.kind);
    }
  };

  const title = trial
    ? trialTitle(trial.daysLeft, i18nT)
    : free
      ? i18nT("Free")
      : currentOption
        ? currentOption.name
        : i18nT("Enterprise");

  const afterEnd = i18nT(
    "After that the organization is read-only for 30 days so you can export your data, then it is deleted.",
  );

  let status: string | null = null;
  if (summary.marketplace === "microsoft" && !canceled) {
    status = i18nT(
      "Billed through Microsoft Marketplace. Change or cancel the plan in the Azure portal.",
    );
  } else if (current === null) {
    status = i18nT(
      "Enterprise is managed by contract. Contact Lodge to change it.",
    );
  } else if (trial && trial.daysLeft === 0) {
    status = i18nT(
      "Your trial ended on {value0}. Your organization moves to the Free plan within a day unless you choose a plan. Nothing is charged for the trial.",
      { value0: day(trial.endsAt) },
    );
  } else if (trial) {
    status = i18nT(
      "Your trial ends on {value0}. Then your organization moves to the Free plan unless you choose a plan. Nothing is charged during the trial.",
      { value0: day(trial.endsAt) },
    );
  } else if (free) {
    status = i18nT(
      "Your organization is on the Free plan. Its allowances refill at the start of each month.",
    );
  } else if (canceled) {
    status = summary.data_deleted_after
      ? i18nT(
          "The plan ended and this organization is read-only. Export its data before {value0}, when it is deleted.",
          { value0: day(summary.data_deleted_after) },
        )
      : i18nT("The plan ended and this organization is read-only.");
  } else if (summary.cancel_at_period_end && nextDate) {
    status = `${i18nT("The plan ends on {value0} and is not charged again.", {
      value0: day(nextDate),
    })} ${afterEnd}`;
  } else if (nextDate && nextCharge) {
    status = summary.card
      ? i18nT("Your card ending {value0} is charged {value1} on {value2}.", {
          value0: summary.card.last4,
          value1: nextCharge,
          value2: day(nextDate),
        })
      : i18nT("Your card is charged {value0} on {value1}.", {
          value0: nextCharge,
          value1: day(nextDate),
        });
  }
  if (status !== null && discountText !== null && !canceled) {
    status = `${status} ${discountText}`;
  }

  const showPortal = summary.stripe_billed && summary.stripe_enabled;
  const paid = current !== null && !free && !trial;
  const canCancel =
    summary.plan_changes_enabled && paid && !summary.cancel_at_period_end;
  const canResume =
    summary.plan_changes_enabled && paid && summary.cancel_at_period_end;

  const pendingText = (action: PendingPlanAction): string => {
    if (action.kind === "cancel") {
      return `${i18nT(
        "The plan ends on {value0} and is not charged again. Everything keeps working until then.",
        { value0: nextDate ? day(nextDate) : "-" },
      )} ${afterEnd}`;
    }
    const option = summary.plan_options.find((o) => o.plan === action.plan);
    const price = option
      ? action.interval === "year"
        ? i18nT("{value0} per year", { value0: dollars(option.yearly_usd) })
        : i18nT("{value0} per month", { value0: dollars(option.monthly_usd) })
      : "-";
    const name = option?.name ?? action.plan;
    return i18nT(
      "{value0} at {value1} starts now. Stripe charges or credits the difference for the rest of this period.",
      { value0: name, value1: price },
    );
  };

  const confirmLabel = (action: PendingPlanAction): string =>
    action.kind === "cancel"
      ? i18nT("Yes, cancel the plan")
      : i18nT("Yes, switch");

  return (
    <div className="space-y-4" data-testid="plan-card">
      <div className="flex flex-wrap items-start justify-between gap-3 rounded border border-border p-3">
        <div className="min-w-0 flex-1 space-y-1">
          <h2 className="text-base font-semibold">{title}</h2>
          {status && <p className="text-sm text-muted-foreground">{status}</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          {showPortal && (
            <Button
              size="sm"
              variant="outline"
              onClick={onOpenPortal}
              disabled={portalBusy || working}
            >
              {portalBusy ? (
                <IconLoader2 size={14} className="animate-spin" />
              ) : (
                <IconCreditCard size={14} />
              )}
              {summary.has_card
                ? i18nT("Card and invoices")
                : i18nT("Add payment method")}
            </Button>
          )}
          {canResume && (
            <Button
              size="sm"
              onClick={() => void run("resume")}
              disabled={working}
            >
              {busy === "resume" ? (
                <IconLoader2 size={14} className="animate-spin" />
              ) : (
                i18nT("Keep my plan")
              )}
            </Button>
          )}
          {canCancel && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => setPending({ kind: "cancel" })}
              disabled={working}
            >
              {i18nT("Cancel plan")}
            </Button>
          )}
        </div>
      </div>

      {pending && (
        <div
          ref={confirmRef}
          role="alertdialog"
          aria-label={i18nT("Confirm the change")}
          className="space-y-2 rounded border selection-glass p-3"
        >
          <p className="text-sm">{pendingText(pending)}</p>
          <div className="flex flex-wrap gap-2">
            <Button
              ref={confirmButtonRef}
              size="sm"
              variant={pending.kind === "cancel" ? "destructive" : "default"}
              onClick={confirmPending}
              disabled={working}
            >
              {working ? (
                <IconLoader2 size={14} className="animate-spin" />
              ) : (
                confirmLabel(pending)
              )}
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={() => setPending(null)}
              disabled={working}
            >
              {i18nT("Never mind")}
            </Button>
          </div>
        </div>
      )}

      {shownError && (
        <p className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {shownError}
        </p>
      )}

      {current !== null && (
        <TenantPlanOptions
          options={paidPlanOptions(summary.plan_options)}
          current={current}
          currentInterval={summary.billing_interval}
          interval={interval}
          onIntervalChange={setBillingInterval}
          trial={trial !== null}
          changesEnabled={summary.plan_changes_enabled}
          endingSoon={summary.cancel_at_period_end}
          busy={working}
          onChoose={setPending}
          onUpgrade={(plan, chosen) => void checkout.upgrade(plan, chosen)}
        />
      )}
    </div>
  );
}
