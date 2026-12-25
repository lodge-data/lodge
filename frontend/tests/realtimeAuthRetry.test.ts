import { describe, expect, it } from "vitest";
import {
  evaluateRealtimeAuthRetry,
  MAX_REALTIME_AUTH_RETRIES,
  resetRealtimeAuthRetryCount,
} from "../src/modules/realtime/authRetry";

describe("evaluateRealtimeAuthRetry", () => {
  it("retries up to the configured limit with linear backoff", () => {
    expect(evaluateRealtimeAuthRetry(0, "expired")).toEqual({
      nextFailureCount: 1,
      retryDelayMs: 500,
      terminalError: null,
    });
    expect(evaluateRealtimeAuthRetry(1, "expired")).toEqual({
      nextFailureCount: 2,
      retryDelayMs: 1000,
      terminalError: null,
    });
    expect(evaluateRealtimeAuthRetry(2, "expired")).toEqual({
      nextFailureCount: MAX_REALTIME_AUTH_RETRIES,
      retryDelayMs: 1500,
      terminalError: null,
    });
  });

  it("stops retrying after the limit and surfaces the provider reason", () => {
    expect(
      evaluateRealtimeAuthRetry(MAX_REALTIME_AUTH_RETRIES, "expired"),
    ).toEqual({
      nextFailureCount: MAX_REALTIME_AUTH_RETRIES + 1,
      retryDelayMs: null,
      terminalError: "expired",
    });
  });

  it("falls back to the default terminal error when the provider omits a reason", () => {
    expect(evaluateRealtimeAuthRetry(MAX_REALTIME_AUTH_RETRIES)).toEqual({
      nextFailureCount: MAX_REALTIME_AUTH_RETRIES + 1,
      retryDelayMs: null,
      terminalError: "Live collaboration refused this session: your access may have changed or the session expired. Reload to try again.",
    });
  });
});

describe("resetRealtimeAuthRetryCount", () => {
  it("preserves the count while reconnecting the same asset", () => {
    expect(resetRealtimeAuthRetryCount("asset-1", "asset-1", 2)).toBe(2);
  });

  it("resets the count when the user opens a different asset", () => {
    expect(resetRealtimeAuthRetryCount("asset-1", "asset-2", 2)).toBe(0);
  });
});
