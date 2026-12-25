import type { I18nContextValue } from "@/lib/i18n/context";

/** The cardless 14-day Growth trial a new organization can start on. */

/** The trial fields of `GET /billing/self` and `GET /billing/self/status`. */
export interface TrialFields {
  plan: string | null;
  billing_state: string;
  /** When the trial ends; null outside a trial. */
  trial_ends_at: string | null;
  /** Whole days left in the trial, rounded up: 1 in its last 24 hours, and 0
   *  once the end has passed but the daily sweep has not yet moved the
   *  organization to Free. Null outside a trial. */
  days_left: number | null;
}

export interface GrowthTrial {
  endsAt: string;
  daysLeft: number;
}

/** Whether a plan and billing state are the Growth trial's. */
export function onGrowthTrial(
  plan: string | null,
  billingState: string,
): boolean {
  return plan === "growth" && billingState === "trialing";
}

/** The trial the organization is on, or null when it is not on one. */
export function growthTrial(fields: TrialFields): GrowthTrial | null {
  if (!onGrowthTrial(fields.plan, fields.billing_state)) {
    return null;
  }
  if (!fields.trial_ends_at || typeof fields.days_left !== "number") {
    return null;
  }
  return {
    endsAt: fields.trial_ends_at,
    daysLeft: Math.max(0, fields.days_left),
  };
}

/** The trial banner appears in the trial's last this-many days. */
export const TRIAL_BANNER_DAYS = 3;

/** Holds the trial end date whose banner was dismissed, so a later trial
 *  (or a changed end date) shows its banner again. */
export const TRIAL_BANNER_DISMISS_KEY = "lodge.growthTrialBanner.dismissedFor";

/** Whether the banner for the trial ending at `endsAt` was dismissed. When
 *  the browser refuses storage the banner counts as not dismissed. */
export function trialBannerDismissed(endsAt: string): boolean {
  try {
    return window.localStorage.getItem(TRIAL_BANNER_DISMISS_KEY) === endsAt;
  } catch {
    return false;
  }
}

/** Remember the dismissal. When the browser refuses storage the banner stays
 *  hidden for this page view only, which is all the browser allows. */
export function rememberTrialBannerDismissed(endsAt: string): void {
  try {
    window.localStorage.setItem(TRIAL_BANNER_DISMISS_KEY, endsAt);
  } catch {
    // Storage is blocked (private mode, quota): the caller's state still hides it.
  }
}

/** The trial's short name with its countdown, as the sidebar and the
 *  Billing card show it. */
export function trialTitle(
  daysLeft: number,
  i18nT: I18nContextValue["t"],
): string {
  return daysLeft === 0
    ? i18nT("Growth trial ended")
    : daysLeft === 1
      ? i18nT("Growth trial, 1 day left")
      : i18nT("Growth trial, {value0} days left", { value0: daysLeft });
}
