import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const controls = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  user: { id: "u1" } as { id: string } | null,
  state: [] as unknown[],
  setters: [] as ReturnType<typeof vi.fn>[],
  index: 0,
  status: null as unknown,
}));
// No DOM in this repo: call the components as functions and drive the real
// handlers found in the returned element tree.
vi.mock("react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react")>()),
  useState: (initial: unknown) => {
    const slot = controls.index++;
    const setter = vi.fn();
    controls.setters[slot] = setter;
    return [
      slot < controls.state.length ? controls.state[slot] : initial,
      setter,
    ];
  },
  useCallback: (callback: unknown) => callback,
  useEffect: () => {},
  useRef: (initial: unknown) => ({ current: initial }),
}));
vi.mock("@/lib/i18n", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/i18n")>()),
  useI18n: () => ({
    locale: "en",
    t: (text: string, values?: Record<string, unknown>) =>
      text.replace(/\{(\w+)\}/g, (_, key: string) => String(values?.[key])),
    formatNumber: (value: number, options?: Intl.NumberFormatOptions) =>
      new Intl.NumberFormat("en-US", options).format(value),
    formatDateTime: (value: string) => `at ${value}`,
  }),
}));
vi.mock("@/lib/format", () => ({
  formatDateTime: (value: string) => `at ${value}`,
}));
vi.mock("@/api/client", () => ({
  apiFetch: controls.apiFetch,
  BASE_URL: "/api",
}));
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ user: controls.user }),
}));
// The shell polls the status once, in BillingStatusProvider; the banner reads it.
vi.mock("@/components/layout/billingStatus", async (importOriginal) => ({
  ...(await importOriginal<
    typeof import("@/components/layout/billingStatus")
  >()),
  useBillingStatus: () => controls.status,
}));

import { BILLING_PAGE, OPEN_UPGRADE_EVENT } from "@/api/planRefusal";
import { BillingStateBanner } from "@/components/layout/BillingStateBanner";
import type { BillingStatus } from "@/components/layout/billingStatus";
import { TenantBillingPanel } from "./TenantBillingPanel";
import {
  TenantPlanCard,
  type PendingPlanAction,
  type PlanSummary,
} from "./TenantPlanCard";
import { TenantPlanLimits } from "./TenantPlanLimits";
import {
  paidPlanOptions,
  yearlyMonthsFree,
  type PaidPlanOption,
  type PlanOption,
} from "./planOptions";
import { TenantPlanOptions } from "./TenantPlanOptions";

type Props = {
  children?: unknown;
  disabled?: boolean;
  onChange?: (event: { target: { value: string } }) => void;
  onClick?: () => Promise<void> | void;
  to?: string;
  id?: string;
};

function elements(node: unknown): ReactElement<Props>[] {
  if (Array.isArray(node)) return node.flatMap(elements);
  if (!node || typeof node !== "object" || !("props" in node)) return [];
  const element = node as ReactElement<Props>;
  return [element, ...elements(element.props.children)];
}

function text(node: unknown): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(text).join(" ");
  if (node && typeof node === "object" && "props" in node)
    return text((node as ReactElement<Props>).props.children);
  return "";
}

function render(component: () => unknown, state: unknown[] = []) {
  controls.index = 0;
  controls.state = state;
  const root = component();
  return { root, tree: elements(root), all: text(root) };
}

function renderBanner(status: unknown, state: unknown[] = []) {
  controls.status = status;
  return render(BillingStateBanner, state);
}

function buttonNamed(tree: ReactElement<Props>[], label: string) {
  const found = tree.find(
    (item) => item.props.onClick && text(item.props.children).includes(label),
  );
  if (!found) throw new Error(`Missing button: ${label}`);
  return found;
}

const ACTIVE: BillingStatus = {
  plan: "starter",
  billing_state: "active",
  write_block: null,
  grace_ends_at: null,
  trial_ends_at: null,
  days_left: null,
  upgrade_offered: false,
};

beforeEach(() => {
  vi.clearAllMocks();
  controls.user = { id: "u1" };
});

describe("billing state banner", () => {
  it("stays hidden while the organization is in good standing", () => {
    expect(renderBanner(ACTIVE).root).toBeNull();
    expect(renderBanner(null).root).toBeNull();
    expect(
      renderBanner({ ...ACTIVE, billing_state: "trialing" }).root,
    ).toBeNull();
  });

  it("stays hidden for a Free organization with no subscription", () => {
    expect(renderBanner({ ...ACTIVE, plan: "free" }).root).toBeNull();
  });

  it("explains a billing restriction and links to the billing page", () => {
    const { tree, all } = renderBanner({
      billing_state: "restricted",
      write_block: "billing_restricted",
      grace_ends_at: null,
    });
    expect(all).toContain("read-only until billing is resolved");
    expect(tree.some((item) => item.props.to === BILLING_PAGE)).toBe(true);
  });

  it("names the spend cap when it is the reason writes stop", () => {
    const { all } = renderBanner({
      ...ACTIVE,
      write_block: "spend_cap_reached",
    });
    expect(all).toContain("reached its monthly spend cap");
  });

  it("gives the grace deadline for a failed payment", () => {
    const { all } = renderBanner({
      billing_state: "past_due",
      write_block: null,
      grace_ends_at: "2026-09-08",
    });
    expect(all).toContain("Update your card before at 2026-09-08");
  });

  it("says a canceled plan left the organization read-only with 30 days to export", () => {
    const { all } = renderBanner({
      billing_state: "canceled",
      write_block: "subscription_canceled",
      grace_ends_at: null,
    });
    expect(all).toContain("plan has ended and it is read-only");
    expect(all).toContain("export your data for 30 days");
  });
});

const TRIAL_ENDS = "2026-12-20T15:00:00Z";
const TRIALING: BillingStatus = {
  plan: "growth",
  billing_state: "trialing",
  write_block: null,
  grace_ends_at: null,
  trial_ends_at: TRIAL_ENDS,
  days_left: 3,
  upgrade_offered: true,
};

/** Render the banner, and the trial reminder it hands off to when it does. */
function banner(status: BillingStatus, state: unknown[] = []) {
  // Slot 0 is the dismissed end date.
  const outer = renderBanner(status, state);
  const root = outer.root as ReactElement<Record<string, unknown>> | null;
  if (!root || typeof root.type !== "function") {
    return {
      ...outer,
      root,
      onDismiss: (): void => {
        throw new Error("No trial banner to dismiss");
      },
    };
  }
  const inner = (root.type as (props: unknown) => unknown)(root.props);
  return {
    root,
    tree: elements(inner),
    all: text(inner),
    onDismiss: root.props.onDismiss as () => void,
  };
}

function stubStorage(stored: string | null) {
  const setItem = vi.fn();
  vi.stubGlobal("window", {
    localStorage: { getItem: vi.fn(() => stored), setItem },
  });
  return setItem;
}

describe("growth trial banner", () => {
  it("stays hidden until the trial's last three days", () => {
    expect(banner({ ...TRIALING, days_left: 4 }).root).toBeNull();
    expect(banner({ ...TRIALING, days_left: 14 }).root).toBeNull();
  });

  it("says how many days are left and opens the plan picker in place", () => {
    const { all, tree } = banner(TRIALING);
    expect(all).toContain(
      "Your Growth trial ends in 3 days. Choose a plan or keep going on Free.",
    );
    expect(tree.some((item) => item.props.to === BILLING_PAGE)).toBe(false);
    const dispatchEvent = vi.fn((event: Event) => {
      event.preventDefault();
      return false;
    });
    const assign = vi.fn();
    vi.stubGlobal("window", { dispatchEvent, location: { assign } });
    void buttonNamed(tree, "Choose a plan").props.onClick?.();
    expect(dispatchEvent).toHaveBeenCalledTimes(1);
    expect((dispatchEvent.mock.calls[0][0] as Event).type).toBe(
      OPEN_UPGRADE_EVENT,
    );
    expect(assign).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });

  it("counts down to the end and says when it has passed", () => {
    expect(banner({ ...TRIALING, days_left: 1 }).all).toContain(
      "Your Growth trial ends in 1 day.",
    );
    expect(banner({ ...TRIALING, days_left: 0 }).all).toContain(
      "Your Growth trial has ended. Choose a plan or keep going on Free.",
    );
  });

  it("stays hidden outside a Growth trial", () => {
    expect(
      banner({ ...TRIALING, billing_state: "active", days_left: null }).root,
    ).toBeNull();
    expect(banner({ ...TRIALING, trial_ends_at: null }).root).toBeNull();
    expect(banner({ ...TRIALING, plan: "starter" }).root).toBeNull();
  });

  it("remembers a dismissal for this trial end date", () => {
    const setItem = stubStorage(null);
    const shown = banner(TRIALING);
    shown.onDismiss();
    expect(setItem).toHaveBeenCalledWith(
      "lodge.growthTrialBanner.dismissedFor",
      TRIAL_ENDS,
    );
    expect(controls.setters[0]).toHaveBeenCalledWith(TRIAL_ENDS);
    expect(banner(TRIALING, [TRIAL_ENDS]).root).toBeNull();
    vi.unstubAllGlobals();
  });

  it("stays dismissed on a later visit and returns for another end date", () => {
    stubStorage(TRIAL_ENDS);
    expect(banner(TRIALING).root).toBeNull();
    expect(
      banner({ ...TRIALING, trial_ends_at: "2027-01-05T15:00:00Z" }).root,
    ).not.toBeNull();
    vi.unstubAllGlobals();
  });

  it("still dismisses for the page view when the browser refuses storage", () => {
    vi.stubGlobal("window", {
      localStorage: {
        getItem: () => {
          throw new Error("blocked");
        },
        setItem: () => {
          throw new Error("blocked");
        },
      },
    });
    const shown = banner(TRIALING);
    expect(shown.root).not.toBeNull();
    shown.onDismiss();
    expect(controls.setters[0]).toHaveBeenCalledWith(TRIAL_ENDS);
    vi.unstubAllGlobals();
  });

  it("gives way to a billing problem", () => {
    const { all } = banner({ ...TRIALING, write_block: "spend_cap_reached" });
    expect(all).toContain("reached its monthly spend cap");
    expect(all).not.toContain("Growth trial");
  });
});

const SUMMARY = {
  ...ACTIVE,
  period_start: "2026-11-01T00:00:00Z",
  period_end: "2026-12-01T00:00:00Z",
  spend_cap_usd: "50",
  month_to_date_microusd: 3_000_000,
  estimated_total_microusd: 9_000_000,
  carried_microusd: 0,
  stripe_billed: true,
  stripe_enabled: true,
  has_card: true,
  plan: "starter",
  billing_interval: "month",
  fee_usd: 29,
  current_period_end: "2026-12-05T00:00:00Z",
  cancel_at_period_end: false,
  canceled_at: null,
  data_deleted_after: null,
  card: { brand: "visa", last4: "4242", exp_month: 12, exp_year: 2030 },
  discount: null,
  next_charge_usd: 29,
  plan_options: [
    {
      plan: "starter",
      name: "Starter",
      monthly_usd: 29,
      yearly_usd: 290,
      max_users: 5,
      max_projects: 3,
      max_concurrent_jobs: 2,
      compute_hours: 20,
      files_gib: 10,
      database_gib: 2,
      features: [],
    },
    {
      plan: "growth",
      name: "Growth",
      monthly_usd: 149,
      yearly_usd: 1490,
      max_users: 25,
      max_projects: null,
      max_concurrent_jobs: 5,
      compute_hours: 100,
      files_gib: 50,
      database_gib: 10,
      features: ["sso", "scim", "audit_log", "audit_streaming"],
    },
  ],
  plan_changes_enabled: true,
  limits: {
    users: { used: 5, limit: 5 },
    projects: { used: 1, limit: 3 },
    concurrent_jobs: { used: 0, limit: 2 },
  },
  usage: [
    {
      metric: "compute_ms",
      unit: "vCPU-hour",
      included_units: 20,
      used_units: 30,
      overage_units: 10,
      overage_usd_per_unit: 0.3,
      amount_microusd: 3_000_000,
    },
  ],
};

// State slots in TenantBillingPanel: summary, invoices, capDraft, busy, error.
const panel = (overrides: Record<string, unknown> = {}, capDraft = "50") =>
  render(TenantBillingPanel, [
    { ...SUMMARY, ...overrides },
    [],
    capDraft,
    null,
    null,
  ]);

describe("what you're using", () => {
  it("is shown for a self-serve plan and not for enterprise", () => {
    const hasLimits = (tree: ReactElement<Props>[]) =>
      tree.some((item) => item.type === TenantPlanLimits);
    expect(hasLimits(panel().tree)).toBe(true);
    expect(hasLimits(panel({ plan: "enterprise" }).tree)).toBe(false);
  });

  it("shows each limit as used of allowed", () => {
    const { all } = render(() => TenantPlanLimits({ limits: SUMMARY.limits }));
    expect(all).toContain("What you're using");
    expect(all).toContain("5 of 5");
    expect(all).toContain("1 of 3");
    expect(all).toContain("Jobs at once");
    expect(all).not.toContain("Compliance suite");
  });

  it("says no limit where the plan sets none", () => {
    const { all } = render(() =>
      TenantPlanLimits({
        limits: { ...SUMMARY.limits, projects: { used: 9, limit: null } },
      }),
    );
    expect(all).toContain("9, no limit");
  });
});

describe("tenant billing panel", () => {
  it("shows the month to date, the usage line and an empty invoice list", () => {
    const { all } = panel();
    expect(all).toContain("$3.00");
    expect(all).toContain("Compute");
    expect(all).toContain("10 vCPU-hour at $0.30 each");
    expect(all).toContain("No invoices yet");
  });

  it("saves a new spend cap and clears it to no cap", async () => {
    controls.apiFetch.mockResolvedValue(SUMMARY);
    await buttonNamed(panel({}, "75.50").tree, "Save").props.onClick?.();
    expect(controls.apiFetch).toHaveBeenLastCalledWith(
      "/billing/self/spend-cap",
      {
        method: "PUT",
        body: JSON.stringify({ spend_cap_usd: "75.50" }),
      },
    );

    await buttonNamed(panel({}, "  ").tree, "Save").props.onClick?.();
    expect(controls.apiFetch).toHaveBeenLastCalledWith(
      "/billing/self/spend-cap",
      {
        method: "PUT",
        body: JSON.stringify({ spend_cap_usd: null }),
      },
    );
  });

  it("refuses a malformed or unchanged cap", () => {
    const malformed = panel({}, "12.345");
    expect(buttonNamed(malformed.tree, "Save").props.disabled).toBe(true);
    expect(malformed.all).toContain("Enter a dollar amount");
    expect(buttonNamed(panel().tree, "Save").props.disabled).toBe(true);
  });

  it("surfaces a refused cap change", async () => {
    controls.apiFetch.mockRejectedValue(
      new Error("Spend cap must be positive"),
    );
    await buttonNamed(panel({}, "10").tree, "Save").props.onClick?.();
    expect(controls.setters[4]).toHaveBeenLastCalledWith(
      "Spend cap must be positive",
    );
  });

  it("warns that a reached cap made the organization read-only", () => {
    expect(panel({ write_block: "spend_cap_reached" }).all).toContain(
      "The cap is reached and the organization is read-only",
    );
  });

  it("puts the plan card above the month and hands it the payment page", async () => {
    const assign = vi.fn();
    vi.stubGlobal("window", { location: { assign } });
    controls.apiFetch.mockResolvedValue({
      url: "https://billing.stripe.test/session",
    });
    const { tree } = panel();
    const card = tree.find((item) => item.type === TenantPlanCard) as
      | ReactElement<{ summary: PlanSummary; onOpenPortal: () => void }>
      | undefined;
    expect(card?.props).toMatchObject({ summary: { plan: "starter" } });

    card?.props.onOpenPortal();
    await Promise.resolve();
    await Promise.resolve();
    expect(controls.apiFetch).toHaveBeenLastCalledWith("/billing/self/portal", {
      method: "POST",
    });
    expect(assign).toHaveBeenCalledWith("https://billing.stripe.test/session");
    vi.unstubAllGlobals();
  });
});

// State slots in TenantPlanCard: interval, busy, error, pending.
const planCard = (
  overrides: Partial<PlanSummary> = {},
  state: unknown[] = [],
  onChange = vi.fn(),
  onOpenPortal = vi.fn(),
) =>
  render(
    () =>
      TenantPlanCard({
        summary: { ...(SUMMARY as unknown as PlanSummary), ...overrides },
        onChange,
        onOpenPortal,
      }),
    state,
  );

describe("tenant plan card status", () => {
  it("gives the renewal charge on an active plan", () => {
    const { all } = planCard();
    expect(all).toContain("Starter");
    expect(all).toContain(
      "Your card ending 4242 is charged $29 on at 2026-12-05T00:00:00Z.",
    );
    expect(all.toLowerCase()).not.toContain("trial");
  });

  it("charges the discounted amount and names the Builders code until it ends", () => {
    const { all } = planCard({
      discount: {
        name: "Lodge Builders",
        percent_off: 100,
        amount_off_usd: null,
        ends_at: "2027-03-23T00:00:00Z",
      },
      next_charge_usd: 0,
    });
    expect(all).toContain(
      "Your card ending 4242 is charged $0 on at 2026-12-05T00:00:00Z.",
    );
    expect(all).toContain(
      "Lodge Builders: 100% off the plan until at 2027-03-23T00:00:00Z.",
    );
  });

  it("still states the charge when the card cannot be read", () => {
    expect(planCard({ card: null }).all).toContain(
      "Your card is charged $29 on at 2026-12-05T00:00:00Z.",
    );
  });

  it("opens the payment page from Card and invoices", () => {
    const onOpenPortal = vi.fn();
    const { tree } = planCard({}, [], vi.fn(), onOpenPortal);
    buttonNamed(tree, "Card and invoices").props.onClick?.();
    expect(onOpenPortal).toHaveBeenCalled();
    expect(planCard({ has_card: false }).all).toContain("Add payment method");
    expect(planCard({ stripe_billed: false }).all).not.toContain(
      "Card and invoices",
    );
    expect(planCard({ stripe_enabled: false }).all).not.toContain(
      "Card and invoices",
    );
  });

  it("gives a canceled plan's deletion date and offers no cancel", () => {
    const { all } = planCard({
      billing_state: "canceled",
      plan_changes_enabled: false,
      data_deleted_after: "2026-12-30T00:00:00Z",
    });
    expect(all).toContain("Export its data before at 2026-12-30T00:00:00Z");
    expect(all).not.toContain("Cancel plan");
  });

  it("names Enterprise as managed by contract and shows no plan cards", () => {
    const { all, tree } = planCard({
      plan: "enterprise",
      billing_interval: null,
      plan_changes_enabled: false,
    });
    expect(all).toContain("Enterprise is managed by contract");
    expect(tree.some((item) => item.type === TenantPlanOptions)).toBe(false);
  });
});

describe("a plan billed through Microsoft Marketplace", () => {
  const MICROSOFT = {
    marketplace: "microsoft" as const,
    stripe_billed: false,
    has_card: false,
    card: null,
    spend_cap_usd: null,
    plan_changes_enabled: false,
  };

  it("says the plan is billed and changed through Microsoft, with no card charge", () => {
    const { all } = planCard(MICROSOFT);
    expect(all).toContain(
      "Billed through Microsoft Marketplace. Change or cancel the plan in the Azure portal.",
    );
    expect(all).not.toContain("is charged");
  });

  it("offers no spend cap, since Microsoft bills no usage above the plan", () => {
    const { all } = panel(MICROSOFT, "");
    expect(all).not.toContain("Monthly spend cap");
  });

  it("still gives the deletion date once the subscription is canceled", () => {
    const { all } = planCard({
      ...MICROSOFT,
      billing_state: "canceled",
      canceled_at: "2026-11-20T00:00:00Z",
      data_deleted_after: "2026-12-20T00:00:00Z",
    });
    expect(all).toContain("Export its data before");
    expect(all).not.toContain("Billed through Microsoft Marketplace");
  });
});

describe("cancelling and keeping the plan", () => {
  it("asks before cancelling the plan and says when it ends", () => {
    const { tree } = planCard();
    buttonNamed(tree, "Cancel plan").props.onClick?.();
    expect(controls.setters[3]).toHaveBeenLastCalledWith({ kind: "cancel" });

    const confirming = planCard({}, ["month", null, null, { kind: "cancel" }]);
    expect(confirming.all).toContain(
      "The plan ends on at 2026-12-05T00:00:00Z and is not charged again.",
    );
    expect(confirming.all).toContain("read-only for 30 days");
    expect(controls.apiFetch).not.toHaveBeenCalled();
  });

  it("cancels on confirmation and hands back the new summary", async () => {
    const next = { ...SUMMARY, cancel_at_period_end: true };
    controls.apiFetch.mockResolvedValue(next);
    const onChange = vi.fn();
    const { tree } = planCard(
      {},
      ["month", null, null, { kind: "cancel" }],
      onChange,
    );
    await buttonNamed(tree, "Yes, cancel the plan").props.onClick?.();
    await Promise.resolve();
    expect(controls.apiFetch).toHaveBeenLastCalledWith(
      "/billing/self/plan/cancel",
      { method: "POST" },
    );
    expect(onChange).toHaveBeenCalledWith(next);
  });

  it("leaves the plan alone when the administrator backs out", () => {
    const { tree } = planCard({}, ["month", null, null, { kind: "cancel" }]);
    buttonNamed(tree, "Never mind").props.onClick?.();
    expect(controls.setters[3]).toHaveBeenLastCalledWith(null);
    expect(controls.apiFetch).not.toHaveBeenCalled();
  });

  it("says when a scheduled cancellation ends the plan and keeps it on request", async () => {
    controls.apiFetch.mockResolvedValue(SUMMARY);
    const { tree, all } = planCard({ cancel_at_period_end: true });
    expect(all).toContain(
      "The plan ends on at 2026-12-05T00:00:00Z and is not charged again.",
    );
    expect(all).not.toContain("Cancel plan");
    await buttonNamed(tree, "Keep my plan").props.onClick?.();
    expect(controls.apiFetch).toHaveBeenLastCalledWith(
      "/billing/self/plan/resume",
      { method: "POST" },
    );
  });

  it("surfaces a refused cancellation", async () => {
    controls.apiFetch.mockRejectedValue(
      new Error("This organization's plan has ended"),
    );
    await buttonNamed(
      planCard({}, ["month", null, null, { kind: "cancel" }]).tree,
      "Yes, cancel the plan",
    ).props.onClick?.();
    await Promise.resolve();
    expect(controls.setters[2]).toHaveBeenLastCalledWith(
      "This organization's plan has ended",
    );
  });
});

describe("switching plans", () => {
  it("confirms a yearly switch with the price before changing the plan", async () => {
    const pending: PendingPlanAction = {
      kind: "switch",
      plan: "growth",
      interval: "year",
    };
    const next = { ...SUMMARY, plan: "growth", billing_interval: "year" };
    controls.apiFetch.mockResolvedValue(next);
    const onChange = vi.fn();
    const { tree, all } = planCard({}, ["year", null, null, pending], onChange);
    expect(all).toContain("Growth at $1,490 per year starts now.");
    await buttonNamed(tree, "Yes, switch").props.onClick?.();
    await Promise.resolve();
    expect(controls.apiFetch).toHaveBeenLastCalledWith("/billing/self/plan", {
      method: "PUT",
      body: JSON.stringify({ plan: "growth", interval: "year" }),
    });
    expect(onChange).toHaveBeenCalledWith(next);
  });

  it("says an active switch is prorated now", () => {
    const { all } = planCard({}, [
      "month",
      null,
      null,
      { kind: "switch", plan: "growth", interval: "month" },
    ]);
    expect(all).toContain(
      "Growth at $149 per month starts now. Stripe charges or credits the difference",
    );
  });
});

const OPTIONS = SUMMARY.plan_options as PaidPlanOption[];

const optionCards = (
  props: Partial<Parameters<typeof TenantPlanOptions>[0]> = {},
) =>
  render(() =>
    TenantPlanOptions({
      options: OPTIONS,
      current: "starter",
      currentInterval: "month",
      interval: "month",
      onIntervalChange: vi.fn(),
      changesEnabled: true,
      endingSoon: false,
      busy: false,
      onChoose: vi.fn(),
      onUpgrade: vi.fn(),
      ...props,
    }),
  );

describe("plan cards", () => {
  it("compare prices, limits and features side by side", () => {
    const { all } = optionCards();
    expect(all).toContain("$29");
    expect(all).toContain("$149");
    expect(all).toContain("5 people");
    expect(all).toContain("Unlimited projects");
    expect(all).toContain("100 compute hours a month");
    expect(all).toContain("Single sign-on (SAML, OIDC) Not included");
    expect(all).toContain("Single sign-on (SAML, OIDC) Included");
    expect(all).toContain("Current plan");
    expect(all).toContain("Your plan");
    expect(all).toContain("or $290 a year, 2 months free");
    expect(all).toContain("Compliance suite");
    expect(all).toContain("Talk to us");
  });

  it("show yearly prices and the months a year saves", () => {
    expect(yearlyMonthsFree(OPTIONS)).toBe(2);
    const { all } = optionCards({ interval: "year" });
    expect(all).toContain("Billed yearly, 2 months free");
    expect(all).toContain("$1,490");
    expect(all).toContain("Switch to yearly");
  });

  it("offer one switch per other plan and hand it up for confirmation", () => {
    const onChoose = vi.fn();
    const { tree } = optionCards({ onChoose });
    buttonNamed(tree, "Switch to Growth").props.onClick?.();
    expect(onChoose).toHaveBeenCalledWith({
      kind: "switch",
      plan: "growth",
      interval: "month",
    });
  });

  it("offer no switches when changes are off", () => {
    const { all } = optionCards({ changesEnabled: false });
    expect(all).not.toContain("Switch to");
    expect(all).toContain("Your plan");
  });

  it("hold switches while a cancellation is scheduled", () => {
    const { all } = optionCards({ endingSoon: true });
    expect(all).not.toContain("Switch to");
    expect(all).toContain("Choose Keep my plan to change plans.");
  });

  it("explain what switching does", () => {
    const { all } = optionCards();
    expect(all).toContain(
      "Stripe prorates the fee for the rest of the period.",
    );
    expect(all).toContain("Switching never removes people or projects.");
  });
});

const FREE_OPTION: PlanOption = {
  plan: "free",
  name: "Free",
  monthly_usd: 0,
  yearly_usd: 0,
  max_users: 3,
  max_projects: 2,
  max_concurrent_jobs: 1,
  compute_hours: 5,
  files_gib: 2,
  database_gib: 0,
  features: [],
};

const FREE = {
  ...SUMMARY,
  plan: "free",
  billing_interval: null,
  fee_usd: null,
  current_period_end: null,
  stripe_billed: false,
  has_card: false,
  card: null,
  next_charge_usd: null,
  spend_cap_usd: null,
  month_to_date_microusd: 0,
  estimated_total_microusd: 0,
  // The server lets a Free organization pay for a plan while Stripe is set up.
  plan_changes_enabled: true,
  plan_options: [FREE_OPTION, ...SUMMARY.plan_options],
  limits: {
    users: { used: 1, limit: 3 },
    projects: { used: 2, limit: 2 },
    concurrent_jobs: { used: 0, limit: 1 },
  },
  usage: [
    {
      metric: "compute_ms",
      unit: "vCPU-hour",
      included_units: 5,
      used_units: 1.25,
      overage_units: 0,
      overage_usd_per_unit: null,
      amount_microusd: 0,
    },
    {
      metric: "storage_bytes",
      unit: "GiB",
      included_units: 2,
      used_units: null,
      overage_units: 0,
      overage_usd_per_unit: null,
      amount_microusd: 0,
    },
  ],
};

// State slots in TenantBillingPanel: summary, invoices, capDraft, busy, error,
// upgradeReturned, upgradeChecks.
const freePanel = (
  overrides: Record<string, unknown> = {},
  upgradeReturned = false,
  upgradeChecks = 0,
) =>
  render(TenantBillingPanel, [
    { ...FREE, ...overrides },
    [],
    "",
    null,
    null,
    upgradeReturned,
    upgradeChecks,
  ]);

describe("the Free plan", () => {
  it("names the plan plainly and offers no cancel, card or charge", () => {
    const { all } = planCard(FREE as unknown as Partial<PlanSummary>);
    expect(all).toContain("Free");
    expect(all).toContain(
      "Your organization is on the Free plan. Its allowances refill at the start of each month.",
    );
    expect(all).not.toContain("Cancel plan");
    expect(all).not.toContain("Card and invoices");
    expect(all).not.toContain("is charged");
  });

  it("offers Starter and Growth as upgrades and never Free itself", () => {
    const { tree } = planCard(FREE as unknown as Partial<PlanSummary>);
    const options = tree.find((item) => item.type === TenantPlanOptions) as
      ReactElement<Parameters<typeof TenantPlanOptions>[0]> | undefined;
    expect(options?.props.current).toBe("free");
    expect(options?.props.changesEnabled).toBe(true);
    expect(options?.props.options.map((option) => option.plan)).toEqual([
      "starter",
      "growth",
    ]);
    expect(paidPlanOptions([FREE_OPTION]).length).toBe(0);
  });

  it("shows an upgrade button on each paid plan with the chosen interval", () => {
    const onUpgrade = vi.fn();
    const { tree, all } = optionCards({
      current: "free",
      currentInterval: null,
      onUpgrade,
    });
    expect(all).not.toContain("Current plan");
    expect(all).not.toContain("Your plan");
    expect(all).toContain(
      "Upgrading opens Stripe to pay. The new plan starts as soon as the payment goes through.",
    );
    buttonNamed(tree, "Upgrade to Starter").props.onClick?.();
    expect(onUpgrade).toHaveBeenLastCalledWith("starter", "month");

    const yearly = optionCards({
      current: "free",
      currentInterval: null,
      interval: "year",
      onUpgrade,
    });
    buttonNamed(yearly.tree, "Upgrade to Growth").props.onClick?.();
    expect(onUpgrade).toHaveBeenLastCalledWith("growth", "year");
  });

  it("offers no upgrade button where Stripe is not set up", () => {
    const { all } = optionCards({
      current: "free",
      currentInterval: null,
      changesEnabled: false,
    });
    expect(all).not.toContain("Upgrade to");
    expect(all).toContain("Upgrades are not available here.");
  });

  it("opens Stripe Checkout for the plan and interval chosen", async () => {
    const assign = vi.fn();
    vi.stubGlobal("window", { location: { assign } });
    controls.apiFetch.mockResolvedValue({
      url: "https://checkout.stripe.com/c/pay",
    });
    const { tree } = planCard(FREE as unknown as Partial<PlanSummary>);
    const options = tree.find((item) => item.type === TenantPlanOptions) as
      ReactElement<Parameters<typeof TenantPlanOptions>[0]> | undefined;

    options?.props.onUpgrade("growth", "year");
    await Promise.resolve();
    await Promise.resolve();

    // Slot 4 is the Checkout hook's busy flag, slot 5 its error.
    expect(controls.setters[4]).toHaveBeenCalledWith(true);
    expect(controls.apiFetch).toHaveBeenLastCalledWith(
      "/billing/self/upgrade",
      {
        method: "POST",
        body: JSON.stringify({ plan: "growth", interval: "year" }),
      },
    );
    expect(assign).toHaveBeenCalledWith("https://checkout.stripe.com/c/pay");
    vi.unstubAllGlobals();
  });

  it("says why an upgrade could not start and frees the buttons", async () => {
    const assign = vi.fn();
    vi.stubGlobal("window", { location: { assign } });
    controls.apiFetch.mockRejectedValue(
      new Error("Only an administrator can upgrade"),
    );
    const { tree } = planCard(FREE as unknown as Partial<PlanSummary>);
    const options = tree.find((item) => item.type === TenantPlanOptions) as
      ReactElement<Parameters<typeof TenantPlanOptions>[0]> | undefined;

    options?.props.onUpgrade("starter", "month");
    await Promise.resolve();
    await Promise.resolve();

    expect(controls.setters[5]).toHaveBeenLastCalledWith(
      "Only an administrator can upgrade",
    );
    expect(controls.setters[4]).toHaveBeenLastCalledWith(false);
    expect(assign).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });

  it("shows the monthly allowances as meters beside the plan's limits", () => {
    const { tree } = freePanel();
    const limits = tree.find((item) => item.type === TenantPlanLimits) as
      ReactElement<Parameters<typeof TenantPlanLimits>[0]> | undefined;
    expect(limits?.props.allowances).toEqual([
      {
        key: "compute_ms",
        label: "Compute (vCPU-seconds)",
        used: 1.25,
        limit: 5,
        unit: "vCPU-hour",
      },
      {
        key: "storage_bytes",
        label: "Blob and warehouse storage (GiB)",
        used: null,
        limit: 2,
        unit: "GiB",
      },
    ]);

    const meters = render(() =>
      TenantPlanLimits({
        limits: FREE.limits,
        allowances: limits?.props.allowances,
      }),
    );
    expect(meters.all).toContain("2 of 2");
    expect(meters.all).toContain("1.25 of 5 vCPU-hour");
    expect(meters.all).toContain("2 GiB included");
    expect(meters.all).toContain(
      "Monthly allowances refill at the start of each month.",
    );
  });

  it("leaves out spend, overage and an empty invoice list", () => {
    const { all } = freePanel();
    expect(all).not.toContain("Monthly spend cap");
    expect(all).not.toContain("Usage above the plan");
    expect(all).not.toContain("Overage");
    expect(all).not.toContain("No invoices yet");
  });

  it("waits for Stripe's confirmation after Checkout returns with upgrade=done", () => {
    const { all, tree } = freePanel({}, true, 0);
    expect(all).toContain(
      "Thanks for upgrading. Lodge is waiting for Stripe to confirm the payment",
    );
    expect(
      tree.some((item) => (item.props as { role?: string }).role === "status"),
    ).toBe(true);
  });

  it("confirms the new plan once Stripe has linked it", () => {
    const { all } = freePanel(
      { plan: "growth", billing_interval: "month", fee_usd: 149 },
      true,
      2,
    );
    expect(all).toContain(
      "Thanks for upgrading. Your organization is now on Growth.",
    );
  });

  it("says to refresh later when Stripe has not confirmed after every check", () => {
    const { all } = freePanel({}, true, 20);
    expect(all).toContain("Stripe has not confirmed the payment yet.");
  });

  it("shows no upgrade note on an ordinary visit", () => {
    expect(freePanel().all).not.toContain("Thanks for upgrading");
  });
});

describe("trial wording only during a trial", () => {
  it("is free of trial copy on the Free plan, a paid plan and the plan cards", () => {
    const surfaces = [
      freePanel().all,
      planCard(FREE as unknown as Partial<PlanSummary>).all,
      planCard().all,
      planCard({ billing_state: "trialing" }).all,
      planCard({}, ["month", null, null, { kind: "cancel" }]).all,
      optionCards().all,
      optionCards({ current: "free", currentInterval: null }).all,
      optionCards({ endingSoon: true }).all,
    ];
    for (const surface of surfaces) {
      expect(surface.toLowerCase()).not.toContain("trial");
      expect(surface).not.toContain("day 14");
    }
  });
});

const TRIAL = {
  ...FREE,
  plan: "growth",
  billing_state: "trialing",
  trial_ends_at: TRIAL_ENDS,
  days_left: 9,
  limits: {
    users: { used: 2, limit: 25 },
    projects: { used: 4, limit: null },
    concurrent_jobs: { used: 0, limit: 5 },
  },
};

const trialPanel = (
  overrides: Record<string, unknown> = {},
  upgradeReturned = false,
  upgradeChecks = 0,
) =>
  render(TenantBillingPanel, [
    { ...TRIAL, ...overrides },
    [],
    "",
    null,
    null,
    upgradeReturned,
    upgradeChecks,
  ]);

describe("the Growth trial", () => {
  const trialCard = (overrides: Record<string, unknown> = {}) =>
    planCard({ ...TRIAL, ...overrides } as unknown as Partial<PlanSummary>);

  it("names the trial and the days left", () => {
    expect(trialCard().all).toContain("Growth trial, 9 days left");
    expect(trialCard({ days_left: 1 }).all).toContain(
      "Growth trial, 1 day left",
    );
    expect(trialCard({ days_left: 0 }).all).toContain("Growth trial ended");
  });

  it("says an ended trial moves to Free unless a plan is chosen", () => {
    const { all } = trialCard({ days_left: 0 });
    expect(all).toContain(
      `Your trial ended on at ${TRIAL_ENDS}. Your organization moves to the Free plan within a day unless you choose a plan.`,
    );
    expect(all).not.toContain("Your trial ends on");
  });

  it("says when it ends and that it moves to Free unless a plan is chosen", () => {
    const { all } = trialCard();
    expect(all).toContain(
      `Your trial ends on at ${TRIAL_ENDS}. Then your organization moves to the Free plan unless you choose a plan.`,
    );
    expect(all).toContain("Nothing is charged during the trial.");
    expect(all).not.toContain("Cancel plan");
    expect(all).not.toContain("Card and invoices");
    expect(all).not.toContain("is charged $");
  });

  it("offers Starter and Growth through Checkout while Stripe is set up", () => {
    const { tree } = trialCard();
    const options = tree.find((item) => item.type === TenantPlanOptions) as
      ReactElement<Parameters<typeof TenantPlanOptions>[0]> | undefined;
    expect(options?.props.trial).toBe(true);
    expect(options?.props.current).toBe("growth");
    expect(options?.props.changesEnabled).toBe(true);
    expect(options?.props.options.map((option) => option.plan)).toEqual([
      "starter",
      "growth",
    ]);
    const offline = trialCard({
      stripe_enabled: false,
      plan_changes_enabled: false,
    }).tree.find(
      (item) => item.type === TenantPlanOptions,
    ) as ReactElement<Parameters<typeof TenantPlanOptions>[0]> | undefined;
    expect(offline?.props.changesEnabled).toBe(false);
  });

  it("opens Stripe Checkout for the plan and interval chosen", async () => {
    const assign = vi.fn();
    vi.stubGlobal("window", { location: { assign } });
    controls.apiFetch.mockResolvedValue({
      url: "https://checkout.stripe.com/c/pay",
    });
    const options = trialCard().tree.find(
      (item) => item.type === TenantPlanOptions,
    ) as ReactElement<Parameters<typeof TenantPlanOptions>[0]> | undefined;

    options?.props.onUpgrade("starter", "year");
    await Promise.resolve();
    await Promise.resolve();

    expect(controls.apiFetch).toHaveBeenLastCalledWith(
      "/billing/self/upgrade",
      {
        method: "POST",
        body: JSON.stringify({ plan: "starter", interval: "year" }),
      },
    );
    expect(assign).toHaveBeenCalledWith("https://checkout.stripe.com/c/pay");
    vi.unstubAllGlobals();
  });

  it("shows a choose button on each plan card, monthly and yearly", () => {
    const onUpgrade = vi.fn();
    const monthly = optionCards({
      current: "growth",
      trial: true,
      currentInterval: null,
      onUpgrade,
    });
    expect(monthly.all).toContain("On trial");
    expect(monthly.all).not.toContain("Your plan");
    expect(monthly.all).not.toContain("Switch to");
    expect(monthly.all).toContain(
      "Choosing a plan opens Stripe to pay. The plan starts as soon as the payment goes through, and the trial ends then.",
    );
    buttonNamed(monthly.tree, "Choose Growth").props.onClick?.();
    expect(onUpgrade).toHaveBeenLastCalledWith("growth", "month");

    const yearly = optionCards({
      current: "growth",
      trial: true,
      currentInterval: null,
      interval: "year",
      onUpgrade,
    });
    buttonNamed(yearly.tree, "Choose Starter").props.onClick?.();
    expect(onUpgrade).toHaveBeenLastCalledWith("starter", "year");
  });

  it("offers no choose button where Stripe is not set up", () => {
    const { all } = optionCards({
      current: "growth",
      trial: true,
      currentInterval: null,
      changesEnabled: false,
    });
    expect(all).not.toContain("Choose ");
    expect(all).toContain("Plans cannot be chosen here.");
  });

  it("shows hard allowances as meters and no spend, overage or invoices", () => {
    const { tree, all } = trialPanel();
    const limits = tree.find((item) => item.type === TenantPlanLimits) as
      ReactElement<Parameters<typeof TenantPlanLimits>[0]> | undefined;
    expect(limits?.props.allowances?.map((meter) => meter.key)).toEqual([
      "compute_ms",
      "storage_bytes",
    ]);
    expect(all).not.toContain("Monthly spend cap");
    expect(all).not.toContain("Usage above the plan");
    expect(all).not.toContain("No invoices yet");
  });

  it("waits for Stripe after Checkout returns and confirms the paid plan", () => {
    expect(trialPanel({}, true, 0).all).toContain(
      "Thanks for upgrading. Lodge is waiting for Stripe to confirm the payment",
    );
    expect(
      trialPanel(
        {
          billing_state: "active",
          trial_ends_at: null,
          days_left: null,
          billing_interval: "month",
        },
        true,
        1,
      ).all,
    ).toContain("Thanks for upgrading. Your organization is now on Growth.");
  });
});
