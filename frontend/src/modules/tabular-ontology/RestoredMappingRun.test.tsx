import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RestoredMappingRun } from "./RestoredMappingRun";
import { cancelTabularMaterializationRun, getTabularMaterializationRun, type TabularOntologyRun } from "./api";
import { phaseProgressDetail, progressFraction } from "./materializationProgress";

// Handler tests use the repo's hook-capture pattern; real-browser checks cover rendering.
const hooks = vi.hoisted(() => ({
  values: [] as unknown[], cursor: 0,
  effects: [] as Array<() => (() => void)>,
}));
vi.mock("react", async (original) => ({
  ...(await original<typeof import("react")>()),
  useState: (initial: unknown) => {
    const index = hooks.cursor++;
    if (!(index in hooks.values)) hooks.values[index] = initial;
    return [hooks.values[index], (value: unknown) => {
      hooks.values[index] = typeof value === "function" ? value(hooks.values[index]) : value;
    }];
  },
  useEffect: (effect: () => (() => void)) => hooks.effects.push(effect),
}));
vi.mock("@/lib/i18n", async (original) => ({
  ...(await original<typeof import("@/lib/i18n")>()),
  useI18n: () => ({ t: (text: string) => text }),
}));
vi.mock("./api", async (original) => ({
  ...(await original<typeof import("./api")>()),
  getTabularMaterializationRun: vi.fn(),
  cancelTabularMaterializationRun: vi.fn(),
}));
const run = {
  id: "parent", status: "completed", rows_processed: 140000,
  property_index: { status: "running_v2", rows_processed: 10000, rows_total: 140000 },
} as TabularOntologyRun;
const children = vi.fn<(run: TabularOntologyRun, cancel: () => void, stopping: boolean) => null>(() => null);
function view() {
  hooks.cursor = 0;
  return RestoredMappingRun({ runId: "parent", children });
}
async function mount() {
  view();
  const cleanup = hooks.effects[0]();
  await Promise.resolve();
  view();
  return cleanup;
}
beforeEach(() => {
  hooks.values = []; hooks.effects = []; hooks.cursor = 0;
  vi.useFakeTimers();
  vi.mocked(getTabularMaterializationRun).mockResolvedValue(run);
  vi.mocked(cancelTabularMaterializationRun).mockResolvedValue(run);
});
afterEach(() => { vi.clearAllMocks(); vi.clearAllTimers(); vi.useRealTimers(); });
describe("restored indexing controls", () => {
  it("restores child counts and cancels the existing parent", async () => {
    const cleanup = await mount();
    expect(phaseProgressDetail(run)).toBe("10,000 / 140,000 indexed");
    expect(progressFraction(run)).toBeCloseTo(1 / 14);
    children.mock.lastCall![1](); await Promise.resolve(); view();
    expect(cancelTabularMaterializationRun).toHaveBeenCalledExactlyOnceWith("parent");
    expect(children).toHaveBeenLastCalledWith(run, expect.any(Function), true);
    cleanup();
  });
  it("allows retry after cancellation failure", async () => {
    vi.mocked(cancelTabularMaterializationRun).mockRejectedValueOnce(new Error("Offline"));
    const cleanup = await mount();
    children.mock.lastCall![1](); await Promise.resolve(); view();
    expect(hooks.values[1]).toEqual({ message: "Offline", retryCancel: true });
    expect(children).toHaveBeenLastCalledWith(run, expect.any(Function), false);
    children.mock.lastCall![1](); await Promise.resolve();
    expect(cancelTabularMaterializationRun).toHaveBeenCalledTimes(2);
    cleanup();
  });
  it("reports failed reads without inventing terminal state", async () => {
    vi.mocked(getTabularMaterializationRun).mockRejectedValueOnce(new Error("Read failed"));
    const cleanup = await mount();
    expect(hooks.values[1]).toEqual({ message: "Read failed", retryCancel: false });
    expect(children).not.toHaveBeenCalled();
    cleanup();
  });
  it("hides terminal work and stops polling", async () => {
    vi.mocked(getTabularMaterializationRun).mockResolvedValue({ ...run, property_index: { status: "completed" } });
    const cleanup = await mount();
    await vi.advanceTimersByTimeAsync(30000);
    expect(children).not.toHaveBeenCalled();
    expect(getTabularMaterializationRun).toHaveBeenCalledOnce();
    cleanup();
  });
  it("cleans up polling on unmount", async () => {
    const cleanup = await mount(); cleanup();
    await vi.advanceTimersByTimeAsync(30000);
    expect(getTabularMaterializationRun).toHaveBeenCalledOnce();
  });
  it.each(["failed", "cancelled"])("keeps child %s visible without polling or cancelling again", async (status) => {
    vi.mocked(getTabularMaterializationRun).mockResolvedValue({ ...run, property_index: { status } });
    const cleanup = await mount();
    expect(children).toHaveBeenCalledOnce();
    children.mock.lastCall![1]();
    await vi.advanceTimersByTimeAsync(30000);
    expect(cancelTabularMaterializationRun).not.toHaveBeenCalled();
    expect(getTabularMaterializationRun).toHaveBeenCalledOnce();
    cleanup();
  });
});
