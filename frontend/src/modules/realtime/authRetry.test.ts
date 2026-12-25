import { describe, expect, it } from "vitest";

import {
  MAX_REALTIME_AUTH_RETRIES,
  evaluateRealtimeAuthRetry,
  realtimeAuthFailureMessage,
} from "./authRetry";

describe("evaluateRealtimeAuthRetry", () => {
  it("retries with linear backoff before giving up", () => {
    const first = evaluateRealtimeAuthRetry(0, "permission-denied");
    expect(first).toEqual({
      nextFailureCount: 1,
      retryDelayMs: 500,
      terminalError: null,
    });
    const last = evaluateRealtimeAuthRetry(
      MAX_REALTIME_AUTH_RETRIES,
      "permission-denied",
    );
    expect(last.retryDelayMs).toBeNull();
    expect(last.terminalError).toBe(
      realtimeAuthFailureMessage("permission-denied"),
    );
  });
});

describe("realtimeAuthFailureMessage", () => {
  it("does not blame the viewer when the deployment cannot admit collaboration", () => {
    const message = realtimeAuthFailureMessage("service-unavailable");
    expect(message).toContain("unavailable on this deployment");
    expect(message).not.toMatch(/permission/i);
  });

  it("explains a refused session instead of echoing the raw reason", () => {
    expect(realtimeAuthFailureMessage("permission-denied")).not.toBe(
      "permission-denied",
    );
    expect(realtimeAuthFailureMessage(undefined)).toBe(
      realtimeAuthFailureMessage("permission-denied"),
    );
  });

  it("passes through a reason it does not recognise", () => {
    expect(realtimeAuthFailureMessage("Realtime token expired")).toBe(
      "Realtime token expired",
    );
  });
});
