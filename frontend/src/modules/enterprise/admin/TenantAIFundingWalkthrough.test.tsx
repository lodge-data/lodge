import { beforeEach, expect, it, vi } from "vitest";
const controls = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  state: [] as unknown[],
  index: 0,
}));
vi.mock("react", async (original) => ({
  ...(await original<typeof import("react")>()),
  useState: (initial: unknown) => [
    controls.state[controls.index++] ?? initial,
    vi.fn(),
  ],
  useEffect: () => {},
}));
vi.mock("@/api/client", () => ({ apiFetch: controls.apiFetch }));
import { TenantAIFundingWalkthrough } from "./TenantAIFundingWalkthrough";
beforeEach(() => {
  controls.index = 0;
  controls.apiFetch.mockReset();
});
it("saves the reviewed coverage and dedicated key without a forced fallback model", async () => {
  const policy = {
    included_monthly_usd: 50,
    included_models: [
      { provider: "openai", model: "chat" },
      { provider: "openai", model: "embed" },
    ],
    after_allowance: "customer_key",
    customer_provider: null,
    customer_model: null,
    request_reservation_usd: 0.1,
  };
  controls.state = [
    {
      providers: [{ id: "openai", name: "OpenAI" }],
      credentials: {},
      models: [],
    },
    policy,
    {
      openai: {
        dedicated: true,
        api_key: "test-only-key",
        api_base: "https://api.openai.com/v1",
      },
    },
    3,
    false,
    null,
    "",
  ];
  controls.apiFetch.mockResolvedValue({ policy });
  const onSaved = vi.fn(),
    onClose = vi.fn();
  const element = TenantAIFundingWalkthrough({
    tenantId: "one",
    tenantName: "One",
    onSaved,
    onClose,
  });
  await element.props.onSubmit();
  const [url, options] = controls.apiFetch.mock.calls[0];
  expect(url).toBe("/admin/tenants/one/ai-funding");
  expect(JSON.parse(options.body)).toEqual({
    policy: { ...policy, mode: "funded", agent_model: null },
    credentials: [
      {
        provider: "openai",
        api_key: "test-only-key",
        api_base: "https://api.openai.com/v1",
      },
    ],
  });
  expect(onSaved).toHaveBeenCalledWith(policy);
  expect(onClose).toHaveBeenCalled();
});
it("does not proceed past credential setup without a dedicated key", () => {
  controls.state = [
    {
      credentials: {},
      providers: [{ id: "openai", name: "OpenAI" }],
      models: [],
    },
    {
      included_monthly_usd: 5,
      included_models: [{ provider: "openai", model: "chat" }],
    },
    {
      openai: {
        dedicated: true,
        api_key: "",
        api_base: "https://api.openai.com/v1",
      },
    },
    2,
  ];
  expect(
    TenantAIFundingWalkthrough({
      tenantId: "one",
      tenantName: "One",
      onSaved: vi.fn(),
      onClose: vi.fn(),
    }).props.canContinue,
  ).toBe(false);
});

it("funds a self-serve tenant once models are included and drops a stale pin", async () => {
  const policy = {
    mode: "customer_only",
    included_monthly_usd: 30,
    included_models: [{ provider: "azure_openai", model: "terra" }],
    after_allowance: "pause",
    customer_provider: null,
    customer_model: null,
    request_reservation_usd: 0.1,
    agent_model: { provider: "openai", model: "removed" },
  };
  controls.state = [
    { providers: [], credentials: {}, models: [] },
    policy,
    {
      azure_openai: { dedicated: false, api_key: "", api_base: "" },
    },
    3,
    false,
    null,
    "",
  ];
  controls.apiFetch.mockResolvedValue({ policy });
  await TenantAIFundingWalkthrough({
    tenantId: "two",
    tenantName: "Two",
    onSaved: vi.fn(),
    onClose: vi.fn(),
  }).props.onSubmit();
  const body = JSON.parse(controls.apiFetch.mock.calls[0][1].body);
  expect(body.policy.mode).toBe("funded");
  expect(body.policy.agent_model).toBeNull();
  expect(body.credentials).toEqual([
    { provider: "azure_openai", use_deployment_default: true },
  ]);
});
