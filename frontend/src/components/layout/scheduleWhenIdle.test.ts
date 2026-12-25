import { describe, expect, it, vi } from "vitest";

import { scheduleWhenIdle } from "./scheduleWhenIdle";

describe("scheduleWhenIdle", () => {
  it("runs the callback from an idle callback when the browser has one", () => {
    let idle: (() => void) | undefined;
    const win = {
      setTimeout: vi.fn(),
      clearTimeout: vi.fn(),
      requestIdleCallback: vi.fn((cb: () => void) => {
        idle = cb;
        return 7;
      }),
      cancelIdleCallback: vi.fn(),
    };
    const callback = vi.fn();
    const cancel = scheduleWhenIdle(callback, win as never);
    expect(callback).not.toHaveBeenCalled();
    idle?.();
    expect(callback).toHaveBeenCalledTimes(1);
    expect(win.setTimeout).not.toHaveBeenCalled();
    cancel();
    expect(win.cancelIdleCallback).toHaveBeenCalledWith(7);
  });

  it("falls back to a timer without idle callbacks", () => {
    vi.useFakeTimers();
    const callback = vi.fn();
    const win = {
      setTimeout: globalThis.setTimeout,
      clearTimeout: globalThis.clearTimeout,
    };
    scheduleWhenIdle(callback, win as never);
    vi.advanceTimersByTime(2000);
    expect(callback).toHaveBeenCalledTimes(1);
    vi.useRealTimers();
  });
});
