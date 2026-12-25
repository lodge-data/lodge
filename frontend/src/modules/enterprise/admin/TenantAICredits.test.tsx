import type { ReactElement } from "react";
import { beforeEach, expect, it, vi } from "vitest";

const controls = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  toast: vi.fn(),
  state: [] as unknown[],
  index: 0,
}));
// No DOM in this repo: call the component as a function and drive the real
// handlers found in the returned element tree.
vi.mock("react", async (original) => ({
  ...(await original<typeof import("react")>()),
  useState: (initial: unknown) => [
    controls.index < controls.state.length
      ? controls.state[controls.index++]
      : (controls.index++, initial),
    vi.fn(),
  ],
  useEffect: () => {},
  useCallback: (callback: unknown) => callback,
}));
vi.mock("@/lib/i18n", () => ({
  useI18n: () => ({
    t: (text: string, values?: Record<string, unknown>) =>
      text.replace(/\{(\w+)\}/g, (_, key: string) => String(values?.[key])),
    formatNumber: (value: number, options?: Intl.NumberFormatOptions) =>
      new Intl.NumberFormat("en-US", options).format(value),
  }),
}));
vi.mock("@/api/client", () => ({ apiFetch: controls.apiFetch }));
vi.mock("sonner", () => ({ toast: { success: controls.toast } }));

import { TenantAICredits } from "./TenantAICredits";

type Props = { children?: unknown; onClick?: () => void };

function elements(node: unknown): ReactElement<Props>[] {
  if (Array.isArray(node)) return node.flatMap(elements);
  if (!node || typeof node !== "object" || !("props" in node)) return [];
  const element = node as ReactElement<Props>;
  return [element, ...elements(element.props.children)];
}

function text(node: unknown): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(text).join("");
  if (node && typeof node === "object" && "props" in node)
    return text((node as ReactElement<Props>).props.children);
  return "";
}

const terra = {
  provider: "azure_openai",
  provider_name: "Azure OpenAI",
  model: "gpt-6.1-terra",
  name: "GPT-6.1 Terra (Azure)",
  input_price_per_1m: 1,
  output_price_per_1m: 5,
};

function render(view: unknown, modelKey: string, amount: number) {
  controls.index = 0;
  controls.state = [view, modelKey, amount, false, null];
  const onChanged = vi.fn();
  const tree = elements(TenantAICredits({ tenantId: "t-1", onChanged }));
  const button = (label: string) => {
    const found = tree.find(
      (item) => text(item) === label && item.props.onClick,
    );
    if (!found) throw new Error(`Missing button: ${label}`);
    return found;
  };
  return { tree, onChanged, button };
}

beforeEach(() => {
  controls.apiFetch.mockReset();
  controls.toast.mockReset();
});

it("gives credits on the chosen model in one step", async () => {
  const granted = {
    policy: {
      mode: "funded",
      included_monthly_usd: 40,
      agent_model: { provider: terra.provider, model: terra.model },
    },
    usage: { consumed_usd: 0, remaining_usd: 40 },
    credit_models: [terra],
  };
  controls.apiFetch.mockResolvedValue(granted);
  const { tree, onChanged, button } = render(
    {
      policy: { mode: "customer_only", included_monthly_usd: 0 },
      usage: null,
      credit_models: [terra],
    },
    "azure_openai/gpt-6.1-terra",
    40,
  );
  expect(text(tree[0])).toContain("This workspace runs on its own AI keys.");
  button("Give credits").props.onClick?.();
  await vi.waitFor(() =>
    expect(onChanged).toHaveBeenCalledWith(granted.policy),
  );
  const [url, options] = controls.apiFetch.mock.calls[0];
  expect(url).toBe("/admin/tenants/t-1/ai-credits");
  expect(options.method).toBe("PUT");
  expect(JSON.parse(options.body)).toEqual({
    provider: "azure_openai",
    model: "gpt-6.1-terra",
    monthly_usd: 40,
  });
});

it("shows what is used and removes credits", async () => {
  const revoked = {
    policy: {
      mode: "customer_only",
      included_monthly_usd: 0,
      agent_model: null,
    },
    usage: null,
    credit_models: [terra],
  };
  controls.apiFetch.mockResolvedValue(revoked);
  const { tree, onChanged, button } = render(
    {
      policy: {
        mode: "funded",
        included_monthly_usd: 40,
        agent_model: { provider: terra.provider, model: terra.model },
      },
      usage: { consumed_usd: 3.2, remaining_usd: 36.8 },
      credit_models: [terra],
    },
    "azure_openai/gpt-6.1-terra",
    40,
  );
  expect(text(tree[0])).toContain(
    "Lodge pays up to $40.00 a month on GPT-6.1 Terra (Azure). $3.20 used this month.",
  );
  button("Remove credits").props.onClick?.();
  await vi.waitFor(() =>
    expect(onChanged).toHaveBeenCalledWith(revoked.policy),
  );
  expect(controls.apiFetch).toHaveBeenCalledWith(
    "/admin/tenants/t-1/ai-credits",
    {
      method: "DELETE",
    },
  );
});
