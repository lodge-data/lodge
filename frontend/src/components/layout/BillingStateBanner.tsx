import { IconAlertTriangle, IconClock, IconX } from "@tabler/icons-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { BILLING_PAGE, openUpgrade } from "@/api/planRefusal";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import {
  TRIAL_BANNER_DAYS,
  growthTrial,
  rememberTrialBannerDismissed,
  trialBannerDismissed,
  type GrowthTrial,
} from "./growthTrial";
import { useBillingStatus } from "./billingStatus";


/**
 * App-wide notice while the organization is past due or read-only for
 * billing, and, in the last days of a Growth trial, a dismissible reminder
 * that the trial is ending. A billing problem always takes the place.
 */
export function BillingStateBanner() {
  const { t: i18nT } = useI18n();
  const status = useBillingStatus();
  // The trial end date dismissed during this page view; storage keeps it
  // across page views.
  const [dismissedFor, setDismissedFor] = useState<string | null>(null);
  if (!status) return null;

  let message: string | null = null;
  if (status.write_block === "billing_restricted") {
    message = i18nT(
      "This organization is read-only until billing is resolved. You can still view and export your data.",
    );
  } else if (status.write_block === "spend_cap_reached") {
    message = i18nT(
      "This organization reached its monthly spend cap and is read-only. Raise the cap to keep working.",
    );
  } else if (status.write_block === "subscription_canceled") {
    message = i18nT(
      "This organization's plan has ended and it is read-only. You can view and export your data for 30 days.",
    );
  } else if (status.billing_state === "past_due") {
    message = status.grace_ends_at
      ? i18nT(
          "A payment failed. Update your card before {value0} to keep this organization editable.",
          { value0: formatDateTime(status.grace_ends_at) },
        )
      : i18nT(
          "A payment failed. Update your card to keep this organization editable.",
        );
  }
  if (!message) {
    const trial = growthTrial(status);
    if (!trial || trial.daysLeft > TRIAL_BANNER_DAYS) return null;
    if (dismissedFor === trial.endsAt || trialBannerDismissed(trial.endsAt)) {
      return null;
    }
    return (
      <TrialEndingBanner
        trial={trial}
        onDismiss={() => {
          rememberTrialBannerDismissed(trial.endsAt);
          setDismissedFor(trial.endsAt);
        }}
      />
    );
  }

  return (
    <div
      role="status"
      aria-live="polite"
      className="fixed inset-x-0 bottom-0 z-[55] flex flex-wrap items-center justify-center gap-2 border-t border-destructive/40 bg-destructive/95 px-3 py-1.5 text-xs text-destructive-foreground shadow-sm"
    >
      <IconAlertTriangle className="h-3.5 w-3.5 shrink-0" />
      <span>{message}</span>
      <Link to={BILLING_PAGE} className="font-medium underline">
        {i18nT("Open Billing & Usage")}
      </Link>
    </div>
  );
}

/** The reminder in a Growth trial's last days. Not an alarm: the
 *  organization keeps working on Free when the trial ends. */
function TrialEndingBanner({
  trial,
  onDismiss,
}: {
  trial: GrowthTrial;
  onDismiss: () => void;
}) {
  const { t: i18nT } = useI18n();
  const message =
    trial.daysLeft === 0
      ? i18nT(
          "Your Growth trial has ended. Choose a plan or keep going on Free.",
        )
      : trial.daysLeft === 1
        ? i18nT(
            "Your Growth trial ends in 1 day. Choose a plan or keep going on Free.",
          )
        : i18nT(
            "Your Growth trial ends in {value0} days. Choose a plan or keep going on Free.",
            { value0: trial.daysLeft },
          );
  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="trial-ending-banner"
      className="fixed inset-x-0 bottom-0 z-[55] flex flex-wrap items-center justify-center gap-2 border-t border-border bg-background/95 px-3 py-1.5 text-xs text-foreground shadow-sm"
    >
      <IconClock className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
      <span>{message}</span>
      <button
        type="button"
        onClick={() => openUpgrade()}
        className="font-medium underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {i18nT("Choose a plan")}
      </button>
      <button
        type="button"
        onClick={onDismiss}
        aria-label={i18nT("Dismiss")}
        className="rounded p-0.5 text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <IconX className="h-3.5 w-3.5" />
      </button>
    </div>
  );
}
