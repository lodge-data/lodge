import { beforeEach, describe, expect, it, vi } from "vitest";
const harness = vi.hoisted(() => ({
  values: [] as unknown[],
  index: 0,
  request: { current: null as AbortController | null },
  cleanup: undefined as (() => void) | undefined,
  apiFetch: vi.fn(),
}));
vi.mock("react", () => ({
  useState: (initial: unknown) => {
    const index = harness.index++;
    if (!(index in harness.values)) harness.values[index] = initial;
    return [
      harness.values[index],
      (value: unknown) => {
        harness.values[index] = value;
      },
    ];
  },
  useRef: () => harness.request,
  useCallback: (callback: unknown) => callback,
  useEffect: (effect: () => () => void) => {
    harness.cleanup = effect();
  },
}));
vi.mock("@/api/client", () => ({ apiFetch: harness.apiFetch }));
vi.mock("@/lib/i18n", () => ({
  defineSourceText: (text: string, values?: Record<string, unknown>) =>
    text.replace(/\{(\w+)\}/g, (_, key: string) => String(values?.[key])),
}));
import { useAdminProjects } from "./useAdminProjects";
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
const summary = [{ id: "one", name: "Project one", active_asset_count: 0 }];
const full = [{ ...summary[0], active_asset_count: 456 }];
async function flush() {
  await Promise.resolve();
  await Promise.resolve();
}
beforeEach(() => {
  harness.cleanup?.();
  harness.index = 0;
  harness.values = [];
  harness.request.current = null;
  harness.apiFetch.mockReset();
});
describe("progressive admin project inventory", () => {
  it("shows project rows while exact counts are pending", async () => {
    const counts = deferred<typeof full>();
    harness.apiFetch
      .mockResolvedValueOnce(summary)
      .mockReturnValueOnce(counts.promise);
    useAdminProjects();
    await flush();
    expect(harness.apiFetch.mock.calls.map(([url]) => url)).toEqual([
      "/admin/projects?view=summary",
      "/admin/projects?view=full",
    ]);
    expect(harness.values.slice(0, 4)).toEqual([summary, false, false, true]);
    counts.resolve(full);
    await flush();
    expect(harness.values.slice(0, 4)).toEqual([full, false, true, false]);
  });
  it("keeps usable rows and reports a failed count request", async () => {
    harness.apiFetch
      .mockResolvedValueOnce(summary)
      .mockRejectedValueOnce(new Error("Timed out"));
    useAdminProjects();
    await flush();
    expect(harness.values.slice(0, 4)).toEqual([summary, false, false, false]);
    expect(harness.values[4]).toBe("Failed to load project counts: Timed out");
  });
  it("reports a failed summary without starting a scan", async () => {
    harness.apiFetch.mockRejectedValueOnce(new Error("Forbidden"));
    useAdminProjects();
    await flush();
    expect(harness.apiFetch).toHaveBeenCalledTimes(1);
    expect(harness.values[1]).toBe(false);
    expect(harness.values[4]).toBe("Forbidden");
  });
  it("skips the full scan for an empty list", async () => {
    harness.apiFetch.mockResolvedValueOnce([]);
    useAdminProjects();
    await flush();
    expect(harness.apiFetch).toHaveBeenCalledTimes(1);
    expect(harness.values.slice(0, 4)).toEqual([[], false, true, false]);
  });
  it("aborts superseded reads and ignores late results", async () => {
    const oldCounts = deferred<typeof full>();
    const newCounts = deferred<typeof full>();
    harness.apiFetch
      .mockResolvedValueOnce(summary)
      .mockReturnValueOnce(oldCounts.promise)
      .mockResolvedValueOnce([{ ...summary[0], name: "Renamed" }])
      .mockReturnValueOnce(newCounts.promise);
    const { load } = useAdminProjects();
    await flush();
    const oldSignal = harness.apiFetch.mock.calls[1][1].signal as AbortSignal;
    const reloaded = load();
    await flush();
    expect(oldSignal.aborted).toBe(true);
    oldCounts.resolve(full);
    await flush();
    expect(harness.values[0]).toEqual([{ ...summary[0], name: "Renamed" }]);
    expect(harness.values[3]).toBe(true);
    newCounts.resolve([{ ...full[0], name: "Renamed" }]);
    await reloaded;
    expect(harness.values[0]).toEqual([{ ...full[0], name: "Renamed" }]);
    expect(harness.values[3]).toBe(false);
  });
  it("cancels on unmount without late state updates", async () => {
    const pending = deferred<typeof summary>();
    harness.apiFetch.mockReturnValueOnce(pending.promise);
    useAdminProjects();
    const before = [...harness.values];
    harness.cleanup?.();
    expect(harness.request.current?.signal.aborted).toBe(true);
    pending.resolve(summary);
    await flush();
    expect(harness.values).toEqual(before);
  });
});
