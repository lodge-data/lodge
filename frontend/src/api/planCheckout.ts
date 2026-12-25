import { useState } from "react";
import { apiFetch } from "@/api/client";
import { extractErrorMessage } from "@/api/response";
import { defineSourceText, defineText, localizeText } from "@/lib/i18n";
import type {
  BillingInterval,
  PlanKey,
} from "@/modules/enterprise/admin/planOptions";

/** Where a Free organization's, or a Growth trial's, upgrade goes: Stripe
 *  Checkout for the plan (backend ``POST /billing/self/upgrade``). */
const UPGRADE_PATH = "/billing/self/upgrade";
/** Stripe's hosted Checkout. The page only ever leaves for it. */
const CHECKOUT_HOST = "checkout.stripe.com";
const UNTRUSTED_CHECKOUT = defineText(
  "The upgrade page did not open. Contact Lodge support.",
);

/** Whether a Checkout link from the server leads to Stripe's Checkout over
 *  HTTPS, so a bad response can never send the page elsewhere or run script. */
export function isStripeCheckoutUrl(value: string): boolean {
  try {
    const url = new URL(value);
    return url.protocol === "https:" && url.hostname === CHECKOUT_HOST;
  } catch {
    return false;
  }
}

/** Open Stripe Checkout for a paid plan. The page leaves when it resolves;
 *  a refusal rejects with the server's message for the caller to show. */
export async function openPlanCheckout(
  plan: PlanKey,
  interval: BillingInterval,
): Promise<void> {
  const { url } = await apiFetch<{ url: string }>(UPGRADE_PATH, {
    method: "POST",
    body: JSON.stringify({ plan, interval }),
  });
  if (!isStripeCheckoutUrl(url)) {
    throw new Error(localizeText(UNTRUSTED_CHECKOUT));
  }
  window.location.assign(url);
}

/** Checkout from a plan picker: `upgrade` opens it, and `busy` stays on
 *  while the page leaves for Stripe. A refusal clears `busy` and sets
 *  `error` to the server's message. */
export function usePlanCheckout(): {
  busy: boolean;
  error: string | null;
  upgrade: (plan: PlanKey, interval: BillingInterval) => Promise<void>;
} {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const upgrade = async (plan: PlanKey, interval: BillingInterval) => {
    setBusy(true);
    setError(null);
    try {
      await openPlanCheckout(plan, interval);
    } catch (cause: unknown) {
      setError(
        extractErrorMessage(
          cause,
          defineSourceText("Failed to open the upgrade page"),
        ),
      );
      setBusy(false);
    }
  };
  return { busy, error, upgrade };
}
