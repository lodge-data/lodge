import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const controls = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  confirm: vi.fn(),
  state: [] as unknown[],
  setters: [] as ReturnType<typeof vi.fn>[],
  index: 0,
}));
// No DOM in this repo: call the components as functions and drive the real
// handlers found in the returned element tree.
vi.mock("react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react")>()),
  useState: (initial: unknown) => {
    const slot = controls.index++;
    const setter = vi.fn();
    controls.setters[slot] = setter;
    return [slot < controls.state.length ? controls.state[slot] : initial, setter];
  },
  useCallback: (callback: unknown) => callback,
  useEffect: () => {},
}));
vi.mock("@/lib/i18n", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/i18n")>()),
  useI18n: () => ({
    locale: "en",
    t: (text: string, values?: Record<string, unknown>) =>
      text.replace(/\{(\w+)\}/g, (_, key: string) => String(values?.[key])),
    formatNumber: (value: number) => String(value),
  }),
}));
vi.mock("@/api/client", () => ({
  apiFetch: controls.apiFetch,
  BASE_URL: "/api",
}));
vi.mock("@/providers/ConfirmProvider", () => ({
  useConfirm: () => controls.confirm,
}));

import { TenantInvoices } from "./TenantInvoices";
import {
  AIFundingSettings,
  ResourcePolicySettings,
  type AIFundingPolicy,
  type ResourcePolicy,
} from "./TenantResourceSettings";

type Props = {
  children?: unknown;
  "aria-label"?: string;
  onChange?: (event: { target: { value: string } }) => void;
  onClick?: () => Promise<void> | void;
  value?: string;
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

function render(component: () => unknown) {
  controls.index = 0;
  return elements(component());
}

function byLabel(tree: ReactElement<Props>[], label: string) {
  const found = tree.find((item) => item.props["aria-label"] === label);
  if (!found) throw new Error(`Missing control: ${label}`);
  return found;
}

beforeEach(() => {
  vi.clearAllMocks();
  controls.state = [];
  controls.setters = [];
});

describe("tenant allowance pricing", () => {
  const settings =
    (onPolicy: (value: ResourcePolicy | null) => void, price?: number) => () =>
      ResourcePolicySettings({
        policy: {
          allowances: [
            { metric: "api_calls", period: "monthly", limit: 5000, overage_usd_per_unit: price },
          ],
          max_concurrent_requests: null,
          max_concurrent_jobs: null,
        },
        onPolicy,
      });

  it("writes an overage price into the allowance and clears it back to a hard cap", () => {
    const onPolicy = vi.fn();
    const price = byLabel(
      render(settings(onPolicy)),
      "Overage price (USD per 1,000 requests)",
    );
    price.props.onChange?.({ target: { value: "2.5" } });
    expect(onPolicy).toHaveBeenLastCalledWith(
      expect.objectContaining({
        allowances: [
          {
            metric: "api_calls",
            period: "monthly",
            limit: 5000,
            overage_usd_per_unit: 2.5,
          },
        ],
      }),
    );
    price.props.onChange?.({ target: { value: "" } });
    expect(onPolicy.mock.lastCall?.[0].allowances[0].overage_usd_per_unit).toBeNull();
  });

  it("keeps the price when the limit changes", () => {
    const onPolicy = vi.fn();
    byLabel(render(settings(onPolicy, 1)), "API requests").props.onChange?.({
      target: { value: "8000" },
    });
    expect(onPolicy.mock.lastCall?.[0].allowances).toEqual([
      { metric: "api_calls", period: "monthly", limit: 8000, overage_usd_per_unit: 1 },
    ]);
  });
});

describe("AI after-allowance billing", () => {
  it("offers billing at cost", () => {
    const funding: AIFundingPolicy = {
      included_monthly_usd: 20,
      after_allowance: "pause",
      customer_provider: null,
      customer_model: null,
      request_reservation_usd: 0.1,
    };
    const onFunding = vi.fn();
    const tree = render(() => AIFundingSettings({ funding, onFunding }));
    const select = tree.find(
      (item) => item.type === "select" && item.props.value === "pause",
    );
    expect(text(select)).toContain("Bill at cost");
    select?.props.onChange?.({ target: { value: "bill" } });
    expect(onFunding).toHaveBeenCalledWith({ ...funding, after_allowance: "bill" });
  });
});

describe("tenant invoices", () => {
  const preview = {
    id: null,
    period_start: "2026-09-01T00:00:00Z",
    status: "preview",
    total_microusd: 57_500_000,
    lines: [
      { kind: "subscription", description: "Monthly subscription", amount_microusd: 49_000_000 },
      {
        kind: "usage",
        metric: "api_calls",
        unit: "1,000 requests",
        included_units: 5,
        used_units: 8.4,
        overage_units: 3.4,
        overage_usd_per_unit: 2.5,
        amount_microusd: 8_500_000,
      },
    ],
    unsettled: [{ metric: "api_calls", reason: "unsettled", count: 3 }],
    finalized_at: null,
    finalized_by: null,
  };
  const draft = { ...preview, id: "inv-1", period_start: "2026-08-01T00:00:00Z", status: "draft" };
  const show = () => {
    controls.state = [preview, [draft]];
    return render(() => TenantInvoices({ tenantId: "tenant-1" }));
  };
  const finalizeButton = (tree: ReactElement<Props>[]) => {
    const button = tree.find((item) => item.props.children === "Finalize");
    if (!button?.props.onClick) throw new Error("Missing Finalize");
    return button.props.onClick;
  };

  it("renders the month-to-date preview lines, total and settlement warning", () => {
    const content = text(show());
    expect(content).toContain("Monthly subscription");
    expect(content).toContain("API requests");
    expect(content).toContain("3.4");
    expect(content).toContain("57.5");
    expect(content).toContain("API requests: 3 requests still settling");
  });

  it("finalizes a draft after confirmation", async () => {
    controls.confirm.mockResolvedValue(true);
    controls.apiFetch.mockImplementation(async (path: string) =>
      path.endsWith("/finalize") ? { ...draft, status: "finalized" } : path.includes("preview") ? preview : [draft],
    );
    await finalizeButton(show())();
    expect(controls.apiFetch).toHaveBeenCalledWith(
      "/admin/tenant-invoices/inv-1/finalize",
      { method: "POST" },
    );
  });

  it("shows the refusal detail when finalization is blocked", async () => {
    controls.confirm.mockResolvedValue(true);
    controls.apiFetch.mockRejectedValue(new Error("Priced usage is still settling"));
    const tree = show();
    const setError = controls.setters[5];
    await finalizeButton(tree)();
    expect(setError).toHaveBeenLastCalledWith("Priced usage is still settling");
  });

  it("does nothing when finalization is not confirmed", async () => {
    controls.confirm.mockResolvedValue(false);
    await finalizeButton(show())();
    expect(controls.apiFetch).not.toHaveBeenCalled();
  });
});
