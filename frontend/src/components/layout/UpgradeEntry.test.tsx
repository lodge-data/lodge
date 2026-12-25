// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const controls = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  checkout: vi.fn(),
  can: true,
  systemAdmin: false,
}));
vi.mock("@/api/client", () => ({
  apiFetch: controls.apiFetch,
  BASE_URL: "/api",
}));
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "u1" } }),
}));
vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminCan: () => ({
    can: (capability: string) =>
      controls.can && capability === "tenant.settings.write",
    systemAdmin: controls.systemAdmin,
  }),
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

import { OPEN_UPGRADE_EVENT } from "@/api/planRefusal";
import { AISettingsAction } from "@/components/AISettingsAction";
import { OpenBillingLink } from "@/components/PlanLimitNotice";
import { BillingStatusProvider } from "./billingStatus";
import { SidebarPlanControl } from "./SidebarPlanControl";
import { UpgradeHost } from "./UpgradeHost";

const OPTIONS = [
  {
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
  },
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
    features: ["sso"],
  },
];

type Status = {
  plan: string;
  billing_state: string;
  write_block: string | null;
  grace_ends_at: string | null;
  trial_ends_at: string | null;
  days_left: number | null;
  upgrade_offered: boolean;
};

const FREE_STATUS: Status = {
  plan: "free",
  billing_state: "active",
  write_block: null,
  grace_ends_at: null,
  trial_ends_at: null,
  days_left: null,
  upgrade_offered: true,
};
const TRIAL_STATUS = {
  ...FREE_STATUS,
  plan: "growth",
  billing_state: "trialing",
  trial_ends_at: "2026-12-20T15:00:00Z",
  days_left: 6,
};
const STARTER_STATUS = {
  ...FREE_STATUS,
  plan: "starter",
  upgrade_offered: false,
};
const MARKETPLACE_FREE_STATUS = { ...FREE_STATUS, upgrade_offered: false };

function summaryFor(status: Status) {
  return {
    ...status,
    billing_interval: null,
    fee_usd: null,
    current_period_end: null,
    cancel_at_period_end: false,
    canceled_at: null,
    data_deleted_after: null,
    plan_options: OPTIONS,
    plan_changes_enabled: true,
    stripe_billed: false,
    marketplace: null,
    stripe_enabled: true,
    has_card: false,
    card: null,
    discount: null,
    next_charge_usd: null,
  };
}

let root: Root;
let host: HTMLDivElement;

function serve(status: Status) {
  controls.apiFetch.mockImplementation(
    async (path: string, init?: RequestInit) => {
      if (path === "/billing/self/status") return status;
      if (path === "/billing/self") return summaryFor(status);
      if (path === "/billing/self/upgrade") return controls.checkout(init);
      throw new Error(`Unexpected request ${path}`);
    },
  );
}

async function settle() {
  for (let i = 0; i < 5; i += 1) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

async function mount(children: React.ReactNode) {
  await act(async () =>
    root.render(
      <MemoryRouter>
        <BillingStatusProvider>
          {children}
          <UpgradeHost />
        </BillingStatusProvider>
      </MemoryRouter>,
    ),
  );
  await settle();
}

function button(name: string): HTMLButtonElement {
  const found = [...document.querySelectorAll("button")].find(
    (item) =>
      item.textContent?.trim() === name ||
      item.getAttribute("aria-label") === name,
  );
  if (!found) throw new Error(`Missing button: ${name}`);
  return found;
}

async function click(element: HTMLElement) {
  await act(async () => element.click());
  await settle();
}

function dialog(): HTMLElement | null {
  return document.querySelector('[data-testid="upgrade-plan-dialog"]');
}

/** Wait for the picker, whose code loads the first time it is asked for,
 *  and for its plans. */
async function openedPicker(): Promise<HTMLElement> {
  for (let i = 0; i < 100; i += 1) {
    const found = dialog();
    if (found && !found.textContent?.includes("Loading plans")) return found;
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 10));
    });
  }
  throw new Error("The plan picker did not open");
}

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  controls.apiFetch.mockReset();
  controls.checkout.mockReset();
  controls.can = true;
  controls.systemAdmin = false;
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("the sidebar plan control", () => {
  it("shows a Free organization's plan with Upgrade one click away", async () => {
    serve(FREE_STATUS);
    await mount(<SidebarPlanControl collapsed={false} />);
    expect(host.textContent).toContain("Free plan");
    await click(button("Upgrade"));
    const picker = await openedPicker();
    expect(picker.textContent).toContain("Choose a plan");
    expect(picker.textContent).toContain("Upgrade to Starter");
    expect(picker.textContent).toContain("Upgrade to Growth");
  });

  it("counts down a Growth trial and offers the plans", async () => {
    serve(TRIAL_STATUS);
    await mount(<SidebarPlanControl collapsed={false} />);
    expect(host.textContent).toContain("Growth trial, 6 days left");
    await click(button("Choose a plan"));
    const picker = await openedPicker();
    expect(picker.textContent).toContain("Your Growth trial ends in 6 days");
    expect(picker.textContent).toContain("Choose Starter");
  });

  it("keeps the plan in the collapsed rail's name", async () => {
    serve(FREE_STATUS);
    await mount(<SidebarPlanControl collapsed />);
    await click(button("Free plan. Upgrade"));
    await openedPicker();
  });

  it.each([
    ["a paid plan", STARTER_STATUS, true, false],
    ["a marketplace-billed organization", MARKETPLACE_FREE_STATUS, true, false],
    ["someone who cannot change the plan", FREE_STATUS, false, false],
    ["a Lodge operator", FREE_STATUS, true, true],
  ])("stays out of the way for %s", async (_, status, can, systemAdmin) => {
    controls.can = can;
    controls.systemAdmin = systemAdmin;
    serve(status);
    await mount(<SidebarPlanControl collapsed={false} />);
    expect(host.textContent).toBe("");
  });
});

describe("the plan picker", () => {
  it("opens Stripe Checkout for the chosen plan and interval", async () => {
    serve(FREE_STATUS);
    controls.checkout.mockResolvedValue({
      url: "https://checkout.stripe.com/c/pay/cs_test_1",
    });
    await mount(<SidebarPlanControl collapsed={false} />);
    await click(button("Upgrade"));
    await openedPicker();
    const yearly = [...document.querySelectorAll("button")].find((item) =>
      item.textContent?.startsWith("Yearly"),
    );
    await click(yearly!);
    expect(yearly?.getAttribute("aria-pressed")).toBe("true");
    await click(button("Upgrade to Growth"));
    expect(controls.checkout).toHaveBeenCalledWith({
      method: "POST",
      body: JSON.stringify({ plan: "growth", interval: "year" }),
    });
    // The page is leaving for Stripe (jsdom does not navigate): no error,
    // and the plans stay busy so nothing is chosen twice.
    expect(dialog()?.querySelector('[role="alert"]')).toBeNull();
    expect(button("Upgrade to Growth").disabled).toBe(true);
  });

  it.each([
    "javascript:alert(1)",
    "https://evil.example/c/pay",
    "http://checkout.stripe.com/c/pay",
    "https://checkout.stripe.com.evil.example/c/pay",
    "/admin",
  ])(
    "never leaves for a Checkout link that is not Stripe's: %s",
    async (url) => {
      serve(FREE_STATUS);
      controls.checkout.mockResolvedValue({ url });
      const before = window.location.href;
      await mount(<SidebarPlanControl collapsed={false} />);
      await click(button("Upgrade"));
      await openedPicker();
      await click(button("Upgrade to Starter"));
      expect(window.location.href).toBe(before);
      expect(dialog()?.querySelector('[role="alert"]')?.textContent).toContain(
        "The upgrade page did not open.",
      );
      expect(button("Upgrade to Starter").disabled).toBe(false);
    },
  );

  it("shows a refused Checkout in place and lets the person try again", async () => {
    serve(FREE_STATUS);
    controls.checkout.mockRejectedValue(new Error("Stripe is unavailable"));
    await mount(<SidebarPlanControl collapsed={false} />);
    await click(button("Upgrade"));
    await openedPicker();
    await click(button("Upgrade to Starter"));
    expect(dialog()?.querySelector('[role="alert"]')?.textContent).toContain(
      "Stripe is unavailable",
    );
    expect(button("Upgrade to Starter").disabled).toBe(false);
  });

  it("says so when the plans cannot load", async () => {
    controls.apiFetch.mockImplementation(async (path: string) => {
      if (path === "/billing/self/status") return FREE_STATUS;
      throw new Error("Billing is down");
    });
    await mount(<SidebarPlanControl collapsed={false} />);
    await click(button("Upgrade"));
    expect((await openedPicker()).textContent).toContain("Billing is down");
  });
});

describe("limit notices", () => {
  it.each([
    ["a plan limit", <OpenBillingLink />, "open-billing"],
    [
      "the used AI allowance",
      <AISettingsAction errorCode="free_ai_limit_reached" />,
      "upgrade-plan",
    ],
  ])("open the picker in place from %s", async (_, notice, testId) => {
    serve(FREE_STATUS);
    await mount(notice);
    const link = host.querySelector<HTMLAnchorElement>(
      `[data-testid="${testId}"]`,
    );
    expect(link?.textContent).toBe("Upgrade");
    // Still a real link, for a page outside the shell.
    expect(link?.getAttribute("href")).toBe("/admin/billing-usage");
    await click(link!);
    await openedPicker();
  });

  it("leave the upgrade unanswered for someone who cannot change the plan", async () => {
    controls.can = false;
    serve(FREE_STATUS);
    await mount(null);
    const event = new CustomEvent(OPEN_UPGRADE_EVENT, { cancelable: true });
    window.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(false);
  });
});
