import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AssetLineageNetworkView } from "./AssetLineageNetworkView";

const harness = vi.hoisted(() => ({
  state: [] as unknown[], cursor: 0,
  effect: null as (() => (() => void)) | null,
  fetch: vi.fn(),
}));
vi.mock("react", async (original) => ({
  ...(await original<typeof import("react")>()),
  useState: (initial: unknown) => {
    const index = harness.cursor++;
    if (!(index in harness.state)) harness.state[index] = initial;
    return [harness.state[index], (next: unknown) => {
      harness.state[index] = typeof next === "function" ? next(harness.state[index]) : next;
    }];
  },
  useEffect: (effect: () => () => void) => { harness.effect = effect; },
}));
vi.mock("@/api/client", () => ({ apiFetch: harness.fetch }));
vi.mock("@/modules/network-analysis/useGraphVisualProps", () => ({
  useGraphVisualProps: () => ({ applyVisualProps: (nodes: unknown[]) => nodes }),
}));
vi.mock("@/modules/network-analysis/NetworkCanvas", () => ({
  NetworkCanvas: () => <div data-testid="network-canvas" />,
}));
vi.mock("@/lib/i18n", () => ({
  getActiveLocale: () => "en-US",
  useI18n: () => ({
    t: (value: string, args: Record<string, string> = {}) =>
      value.replace(/\{(\w+)\}/g, (token, key: string) => args[key] ?? token),
  }),
}));
function render(entityId = "team", hops = 2) {
  harness.cursor = 0;
  return renderToStaticMarkup(<MemoryRouter>
    <AssetLineageNetworkView projectId="project" entityId={entityId} hops={hops} />
  </MemoryRouter>);
}
const response = {
  nodes: Array.from({ length: 500 }, () => ({})), edges: Array.from({ length: 499 }, () => ({})),
  meta: { graph_projection: { status: "fresh" }, graph_window: { has_more_nodes: true } },
};
const settle = () => new Promise<void>((resolve) => setImmediate(resolve));
let cleanup: (() => void) | undefined;
describe("entity profile network preview", () => {
  beforeEach(() => {
    harness.state = [];
    harness.fetch.mockReset().mockResolvedValue(response);
    vi.stubGlobal("window", { setTimeout, clearTimeout });
  });
  afterEach(() => { cleanup?.(); vi.unstubAllGlobals(); });
  it("bounds the focus without project totals and labels incomplete results", async () => {
    expect(render()).toContain("Loading network...");
    cleanup = harness.effect!(); await settle();
    const [url, { signal }] = harness.fetch.mock.calls[0];
    const params = new URL(url, "https://example.test").searchParams;
    expect(Object.fromEntries(params)).toMatchObject({
      center_entity_id: "team", hops: "2", max_nodes: "500", max_edges: "6000", include_totals: "false",
    });
    expect(signal.aborted).toBe(false);
    expect(render()).toContain("Preview: 500 entities, 499 relationships");
    expect(render()).toContain('href="/projects/project/network"');
    cleanup(); expect(signal.aborted).toBe(true);
  });
  it("shows a retryable error when the graph is not ready", async () => {
    harness.fetch.mockResolvedValue({ ...response, meta: { graph_projection: { status: "stale" } } });
    render(); cleanup = harness.effect!(); await settle();
    expect(render()).toContain("Network is being updated. Try again shortly.");
    expect(render()).toContain("Retry");
    expect(render()).not.toContain("network-canvas");
  });
  it("does not publish a late response after navigation", async () => {
    let resolve!: (value: unknown) => void;
    harness.fetch.mockReturnValue(new Promise((done) => { resolve = done; }));
    render(); cleanup = harness.effect!(); cleanup();
    resolve(response); await settle();
    expect(render()).toContain("Loading network...");
    expect(render()).not.toContain("network-canvas");
  });
  it("surfaces request failures and permits retry", async () => {
    harness.fetch.mockRejectedValue(new Error("Request failed"));
    render(); cleanup = harness.effect!(); await settle();
    expect(render()).toContain('role="alert"');
    expect(render()).toContain("Request failed");
    expect(render()).toContain("Retry");
  });
});
