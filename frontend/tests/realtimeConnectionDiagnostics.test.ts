import { describe, expect, it, vi } from "vitest";
import {
  realtimeStartupDiagnostic,
  scheduleRealtimeStartupTimeout,
} from "../src/modules/realtime/connectionDiagnostics";

describe("realtimeStartupDiagnostic", () => {
  it("explains https pages receiving plain ws urls", () => {
    vi.stubGlobal("window", { location: { protocol: "https:" } });

    expect(
      realtimeStartupDiagnostic("ws://app.example.org/realtime-collab"),
    ).toContain("HTTPS page received a plain ws:// collaboration URL");

    vi.unstubAllGlobals();
  });

  it("explains unreachable wss endpoints as proxy or CSP problems", () => {
    vi.stubGlobal("window", { location: { protocol: "https:" } });

    const message = realtimeStartupDiagnostic(
      "wss://app.example.org/realtime-collab",
    );

    expect(message).toContain("could not connect to wss://app.example.org");
    expect(message).toContain("WebSocket upgrade headers");
    expect(message).toContain("CSP connect-src allows wss:");

    vi.unstubAllGlobals();
  });

  it("rejects malformed collaboration urls", () => {
    expect(realtimeStartupDiagnostic("not a url")).toContain(
      "not a valid WebSocket URL",
    );
  });
});

describe("scheduleRealtimeStartupTimeout", () => {
  it("fires the diagnostic after the timeout", () => {
    vi.useFakeTimers();
    vi.stubGlobal("window", timerWindow());
    const abort = new AbortController();
    const onTimeout = vi.fn();

    scheduleRealtimeStartupTimeout({
      wsUrl: "wss://app.example.org/realtime-collab",
      signal: abort.signal,
      onTimeout,
      timeoutMs: 5,
    });
    vi.advanceTimersByTime(5);

    expect(onTimeout).toHaveBeenCalledWith(
      expect.stringContaining("wss://app.example.org/realtime-collab"),
    );

    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("does not fire after abort", () => {
    vi.useFakeTimers();
    vi.stubGlobal("window", timerWindow());
    const abort = new AbortController();
    const onTimeout = vi.fn();

    scheduleRealtimeStartupTimeout({
      wsUrl: "wss://app.example.org/realtime-collab",
      signal: abort.signal,
      onTimeout,
      timeoutMs: 5,
    });
    abort.abort();
    vi.advanceTimersByTime(5);

    expect(onTimeout).not.toHaveBeenCalled();

    vi.useRealTimers();
    vi.unstubAllGlobals();
  });
});

function timerWindow() {
  return {
    location: { protocol: "https:" },
    setTimeout: globalThis.setTimeout.bind(globalThis),
    clearTimeout: globalThis.clearTimeout.bind(globalThis),
  };
}
