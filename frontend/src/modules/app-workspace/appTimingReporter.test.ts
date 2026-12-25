import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppTimingAggregator } from "./appTimingAggregator";
import { startAppTimingReporter } from "./appTimingReporter";

function fakeWindow(visibility: "visible" | "hidden" = "visible") {
  const listeners = new Map<string, () => void>();
  const target = {
    document: { visibilityState: visibility as DocumentVisibilityState },
    addEventListener: vi.fn((type: string, listener: () => void) => {
      listeners.set(type, listener);
    }),
    removeEventListener: vi.fn((type: string) => {
      listeners.delete(type);
    }),
  };
  return { target, listeners };
}

describe("timing reporter", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("sends only what was recorded since the last report, on its interval", async () => {
    const aggregator = new AppTimingAggregator();
    const send = vi.fn().mockResolvedValue({ stored: true });
    const { target } = fakeWindow();
    const stop = startAppTimingReporter({ aggregator, send, intervalMs: 1_000, target });

    await vi.advanceTimersByTimeAsync(1_000);
    expect(send).not.toHaveBeenCalled();

    aggregator.recordScreen("Roster", 30);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(send).toHaveBeenCalledOnce();
    expect(send.mock.calls[0][0].screens.Roster.count).toBe(1);

    await vi.advanceTimersByTimeAsync(5_000);
    expect(send).toHaveBeenCalledOnce();
    stop();
  });

  it("flushes when the page is hidden or unloaded, and once more on stop", () => {
    const aggregator = new AppTimingAggregator();
    const send = vi.fn().mockResolvedValue({ stored: true });
    const { target, listeners } = fakeWindow("hidden");
    const stop = startAppTimingReporter({ aggregator, send, target });

    aggregator.recordScreen("A", 1);
    listeners.get("visibilitychange")?.();
    expect(send).toHaveBeenCalledTimes(1);

    aggregator.recordScreen("B", 1);
    listeners.get("pagehide")?.();
    expect(send).toHaveBeenCalledTimes(2);

    aggregator.recordScreen("C", 1);
    stop();
    expect(send).toHaveBeenCalledTimes(3);
    expect(listeners.size).toBe(0);
  });

  it("does not flush on becoming visible", () => {
    const aggregator = new AppTimingAggregator();
    const send = vi.fn().mockResolvedValue({ stored: true });
    const { target, listeners } = fakeWindow("visible");
    startAppTimingReporter({ aggregator, send, target });
    aggregator.recordScreen("A", 1);
    listeners.get("visibilitychange")?.();
    expect(send).not.toHaveBeenCalled();
  });

  it("drops a slice the server refused and keeps reporting", async () => {
    const aggregator = new AppTimingAggregator();
    const send = vi.fn().mockRejectedValueOnce(new Error("422")).mockResolvedValue({ stored: true });
    const onError = vi.fn();
    const { target } = fakeWindow();
    startAppTimingReporter({ aggregator, send, intervalMs: 1_000, target, onError });

    aggregator.recordScreen("A", 1);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(onError).toHaveBeenCalledOnce();

    aggregator.recordScreen("B", 1);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(send).toHaveBeenCalledTimes(2);
    expect(Object.keys(send.mock.calls[1][0].screens)).toEqual(["B"]);
  });
});
