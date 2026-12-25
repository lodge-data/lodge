import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// Hook-capture pattern (see RestoredMappingRun.test.tsx): useTableRowsPreview
// is a hook, not a component, so it is called directly as a function with
// react's useState/useEffect swapped for a tiny in-memory capture.
const hooks = vi.hoisted(() => ({
  values: [] as unknown[],
  cursor: 0,
  effects: [] as Array<{ effect: () => void | (() => void); deps: unknown[] }>,
}));
vi.mock("react", async (original) => ({
  ...(await original<typeof import("react")>()),
  useState: (initial: unknown) => {
    const index = hooks.cursor++;
    if (!(index in hooks.values)) hooks.values[index] = initial;
    return [
      hooks.values[index],
      (value: unknown) => {
        hooks.values[index] =
          typeof value === "function" ? value(hooks.values[index]) : value;
      },
    ];
  },
  useEffect: (effect: () => void | (() => void), deps: unknown[]) => {
    hooks.effects.push({ effect, deps });
  },
}));

const apiFetch = vi.fn();
vi.mock("@/api/client", () => ({ apiFetch }));

const { useTableRowsPreview } = await import("./useTableRowsPreview");
const { ApiRequestError } = await import("@/api/response");

function view(args: Parameters<typeof useTableRowsPreview>[0]) {
  hooks.cursor = 0;
  // The React hooks are replaced by the capture above for this test.
  // eslint-disable-next-line react-hooks/rules-of-hooks
  return useTableRowsPreview(args);
}

async function mount(args: Parameters<typeof useTableRowsPreview>[0]) {
  view(args);
  const last = hooks.effects.at(-1);
  last?.effect();
  await Promise.resolve();
  await Promise.resolve();
  return view(args);
}

beforeEach(() => {
  hooks.values = [];
  hooks.effects = [];
  hooks.cursor = 0;
  apiFetch.mockReset();
});
afterEach(() => {
  vi.clearAllMocks();
});

describe("useTableRowsPreview", () => {
  it("requests the read-only preview endpoint and surfaces a ready page", async () => {
    const page = {
      columns: ["a", "b"],
      rows: [{ a: "1", b: "2" }],
      total_rows: 1,
      offset: 0,
      has_more: false,
    };
    apiFetch.mockResolvedValue(page);
    const state = await mount({ tableId: "t1", limit: 25, offset: 0 });
    expect(apiFetch).toHaveBeenCalledTimes(1);
    const [url, init] = apiFetch.mock.calls[0];
    expect(url).toBe("/tables/t1/preview?limit=25&offset=0");
    expect(init?.signal).toBeInstanceOf(AbortSignal);
    // Read-only: init carries no method override (GET) and no body.
    expect(init?.method).toBeUndefined();
    expect(init?.body).toBeUndefined();
    expect(state).toEqual({ status: "ready", page });
  });

  it("includes as_of_transaction only when previewing a historical version", async () => {
    apiFetch.mockResolvedValue({
      columns: [],
      rows: [],
      total_rows: 0,
      offset: 0,
      has_more: false,
    });
    await mount({
      tableId: "t1",
      limit: 25,
      offset: 0,
      asOfTransaction: "txn-123",
    });
    const [url] = apiFetch.mock.calls[0];
    expect(url).toContain("as_of_transaction=txn-123");
  });

  it("maps a 403 to a denied state, not a destructive error", async () => {
    apiFetch.mockRejectedValue(
      new ApiRequestError({
        status: 403,
        message: "This action requires the tenant.ontology.manage capability",
      }),
    );
    const state = await mount({ tableId: "t1", limit: 25, offset: 0 });
    expect(state).toEqual({ status: "denied" });
  });

  it("maps any other failure to an error state", async () => {
    apiFetch.mockRejectedValue(new Error("boom"));
    const state = await mount({ tableId: "t1", limit: 25, offset: 0 });
    expect(state).toEqual({ status: "error", message: "boom" });
  });

  it("does not fetch at all when disabled", async () => {
    view({ tableId: "t1", limit: 25, offset: 0, enabled: false });
    expect(hooks.effects.at(-1)?.effect()).toBeUndefined();
    expect(apiFetch).not.toHaveBeenCalled();
  });
});
