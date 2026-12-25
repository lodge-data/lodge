import {
  createContext,
  createElement,
  useContext,
  type ReactNode,
} from "react";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { usePolledGet } from "@/hooks/usePolledGet";
import { useAuth } from "@/providers/AuthProvider";
import type { TrialFields } from "./growthTrial";

/** Wire shape of ``GET /billing/self/status``. */
export interface BillingStatus extends TrialFields {
  /** ``free``, ``starter``, ``growth`` or ``enterprise``; null without an organization. */
  plan: string | null;
  /** Mirrors backend ``BillingState``. A Free organization has no
   *  subscription and is ``active``, in good standing, so it gets no banner.
   *  ``trialing`` is the cardless Growth trial. */
  billing_state: "trialing" | "active" | "past_due" | "restricted" | "canceled";
  write_block:
    "billing_restricted" | "spend_cap_reached" | "subscription_canceled" | null;
  grace_ends_at: string | null;
  /** On Free or the cardless Growth trial and not billed through a
   *  marketplace: the organization upgrades from the in-app plan picker. */
  upgrade_offered: boolean;
}

// Billing state moves at most hourly (dunning) and the spend-cap flag at most
// once a minute; a refused write already answers 402 with its own message.
const POLL_INTERVAL_MS = 5 * 60_000;

// Undefined outside a provider; null until the status loads.
const BillingStatusContext = createContext<BillingStatus | null | undefined>(
  undefined,
);

/** Polls the caller's organization billing state while someone is signed
 *  in, once for the whole shell: the banner, the sidebar plan and the
 *  upgrade host all read this one poll. */
export function BillingStatusProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  const status = usePolledGet<BillingStatus>(
    user ? "/billing/self/status" : null,
    POLL_INTERVAL_MS,
  ).data;
  return createElement(
    BillingStatusContext.Provider,
    { value: status },
    children,
  );
}

/** The caller's organization billing state; null until it loads or when no
 *  one is signed in. */
export function useBillingStatus(): BillingStatus | null {
  const context = useContext(BillingStatusContext);
  if (context === undefined) {
    throw new Error("useBillingStatus needs a BillingStatusProvider");
  }
  return context;
}

/** The organization's billing status, and whether this person is offered the
 *  plan picker: the server offers it to the organization (Free or the Growth
 *  trial, not marketplace-billed) and they may change its plan (``POST /billing/self/upgrade`` needs
 *  ``tenant.settings.write``). A Lodge operator manages plans from the
 *  operator console, as on Billing & Usage, so is never offered it. */
export function useUpgradeOffer(): {
  status: BillingStatus | null;
  offered: boolean;
} {
  const status = useBillingStatus();
  const { can, systemAdmin } = useAdminCan();
  return {
    status,
    offered:
      status?.upgrade_offered === true &&
      !systemAdmin &&
      can("tenant.settings.write"),
  };
}
