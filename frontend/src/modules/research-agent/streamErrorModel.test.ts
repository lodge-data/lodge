import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  classifyStreamError,
  copyableStreamErrorText,
  describeCaughtStreamError,
  startRetryCountdown,
  STREAM_ERROR_AUTO_RETRY_SECONDS,
  STREAM_ERROR_TITLES,
  streamStartError,
} from "./streamErrorModel";

describe("copyableStreamErrorText", () => {
  // Live report: the copied text began with "[object Object]" because the
  // title descriptor was joined into the string untranslated. The titles are
  // passed here exactly as the card passes them: as descriptors.
  it("puts the localized title, message and detail on the clipboard", () => {
    const text = copyableStreamErrorText(
      STREAM_ERROR_TITLES.internal,
      "The AI provider rejected the API key this chat uses.",
      "api.openai.com answered HTTP 401 (expired_secret_key): Your API key has expired.",
    );
    expect(text).toBe(
      [
        "The run hit an error",
        "The AI provider rejected the API key this chat uses.",
        "",
        "Details:",
        "api.openai.com answered HTTP 401 (expired_secret_key): Your API key has expired.",
      ].join("\n"),
    );
    expect(text).not.toContain("[object Object]");
  });

  it("omits the details block when there is no detail", () => {
    expect(
      copyableStreamErrorText(
        STREAM_ERROR_TITLES.timeout,
        "The request timed out.",
        null,
      ),
    ).toBe("The model provider timed out\nThe request timed out.");
  });
});

describe("classifyStreamError", () => {
  it("classifies the backend rate-limit bucket message", () => {
    expect(
      classifyStreamError(
        "The selected model provider rejected the request because of a " +
          "quota or rate-limit error.",
        null,
      ),
    ).toBe("rate_limit");
  });

  it("classifies a raw 429 detail even when the message is generic", () => {
    expect(
      classifyStreamError(
        "The research agent encountered an internal error.",
        "APIStatusError: Error code: 429 - Too Many Requests",
      ),
    ).toBe("rate_limit");
  });

  it("classifies provider RESOURCE_EXHAUSTED and overloaded errors as rate limits", () => {
    expect(classifyStreamError("RESOURCE_EXHAUSTED", null)).toBe("rate_limit");
    expect(
      classifyStreamError("Internal error", "overloaded_error: try later"),
    ).toBe("rate_limit");
  });

  it("prefers rate limit over network markers in the same error", () => {
    expect(
      classifyStreamError("429 Too Many Requests: connection closed", null),
    ).toBe("rate_limit");
  });

  it("classifies a Responses context error before the generic socket marker", () => {
    expect(
      classifyStreamError(
        "The research agent encountered an internal error.",
        'RuntimeError: Responses WebSocket error: {"code":"context_length_exceeded"}',
      ),
    ).toBe("context_length");
  });

  it("classifies provider timeouts", () => {
    expect(classifyStreamError("Request timed out", null)).toBe("timeout");
    expect(
      classifyStreamError(
        "Internal error",
        "DeadlineExceeded: deadline exceeded",
      ),
    ).toBe("timeout");
    expect(classifyStreamError("Stream failed: 504", null)).toBe("timeout");
  });

  it("classifies connection timeouts as timeout, not network", () => {
    expect(classifyStreamError("connection timed out", null)).toBe("timeout");
  });

  it("does not mislabel an invalid Responses continuation as a network drop", () => {
    expect(
      classifyStreamError(
        "The research agent encountered an internal error.",
        'Responses WebSocket error: {"message":"Invalid `previous_response_id`.","type":"invalid_request_error"}',
      ),
    ).toBe("internal");
  });

  it("classifies network drops", () => {
    expect(classifyStreamError("Failed to fetch", null)).toBe("network");
    expect(
      classifyStreamError(
        "Internal error",
        "[Errno 8] nodename nor servname provided, or not known",
      ),
    ).toBe("network");
    expect(classifyStreamError("Connection reset by peer", null)).toBe(
      "network",
    );
    expect(classifyStreamError("Stream failed: 503", null)).toBe("network");
  });

  it("classifies terminal tool failures", () => {
    expect(
      classifyStreamError("Tool execution failed: open_workspace_tab", null),
    ).toBe("tool_failure");
    expect(
      classifyStreamError("Internal error", "tool call rejected by provider"),
    ).toBe("tool_failure");
  });

  it("falls back to internal for unrecognized errors", () => {
    expect(
      classifyStreamError(
        "Object of type datetime is not JSON serializable",
        null,
      ),
    ).toBe("internal");
    expect(
      classifyStreamError(
        "The selected model provider rejected the request because its " +
          "prepayment credits are depleted.",
        null,
      ),
    ).toBe("internal");
    expect(classifyStreamError("", null)).toBe("internal");
  });
});

describe("describeCaughtStreamError", () => {
  it("maps a fetch failure to a network drop and keeps the raw detail", () => {
    const described = describeCaughtStreamError(
      new TypeError("Failed to fetch"),
    );
    expect(described.kind).toBe("network");
    expect(described.detail).toBe("Failed to fetch");
    expect(described.message).toBe(
      "The connection to Lodge dropped before the run finished.",
    );
  });

  it("maps a 429 stream-start failure to a rate limit", () => {
    const described = describeCaughtStreamError(
      new Error("Stream failed: 429"),
    );
    expect(described.kind).toBe("rate_limit");
    expect(described.detail).toBe("Stream failed: 429");
  });

  it("does not blame the model provider when the person's own chats are the limit", async () => {
    const refusal = await streamStartError(
      new Response(
        JSON.stringify({ detail: { code: "too_many_runs", message: "Wait for one." } }),
        { status: 429 },
      ),
    );
    const described = describeCaughtStreamError(refusal);
    expect(described.kind).toBe("too_many_runs");
    expect(described.message).toContain("Several of your chats are still working");
  });

  it("maps unknown failures to internal", () => {
    expect(describeCaughtStreamError(new Error("boom")).kind).toBe("internal");
  });

  it("describes context exhaustion as compaction failure, not a network drop", () => {
    const described = describeCaughtStreamError(
      new Error("maximum context length exceeded on Responses WebSocket"),
    );
    expect(described.kind).toBe("context_length");
    expect(described.message).toContain("context limit");
  });
});

describe("startRetryCountdown", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("ticks once per second from the start value down to zero, then fires once", () => {
    const ticks: number[] = [];
    const onFire = vi.fn();
    startRetryCountdown({
      seconds: STREAM_ERROR_AUTO_RETRY_SECONDS,
      onTick: (remaining) => ticks.push(remaining),
      onFire,
    });

    // Synchronous initial tick shows the full countdown immediately.
    expect(ticks).toEqual([60]);

    vi.advanceTimersByTime(59_000);
    expect(onFire).not.toHaveBeenCalled();
    expect(ticks[ticks.length - 1]).toBe(1);

    vi.advanceTimersByTime(1_000);
    expect(onFire).toHaveBeenCalledTimes(1);
    expect(ticks[ticks.length - 1]).toBe(0);
    expect(ticks).toHaveLength(61);

    // No further ticks or fires after completion.
    vi.advanceTimersByTime(10_000);
    expect(onFire).toHaveBeenCalledTimes(1);
    expect(ticks).toHaveLength(61);
  });

  it("cancel stops ticking and prevents firing", () => {
    const ticks: number[] = [];
    const onFire = vi.fn();
    const handle = startRetryCountdown({
      seconds: 60,
      onTick: (remaining) => ticks.push(remaining),
      onFire,
    });

    vi.advanceTimersByTime(5_000);
    expect(ticks).toEqual([60, 59, 58, 57, 56, 55]);

    handle.cancel();
    vi.advanceTimersByTime(120_000);
    expect(onFire).not.toHaveBeenCalled();
    expect(ticks).toHaveLength(6);
  });

  it("fires immediately when started at zero", () => {
    const ticks: number[] = [];
    const onFire = vi.fn();
    startRetryCountdown({
      seconds: 0,
      onTick: (remaining) => ticks.push(remaining),
      onFire,
    });
    expect(ticks).toEqual([0]);
    expect(onFire).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(10_000);
    expect(onFire).toHaveBeenCalledTimes(1);
  });
});

describe("session expiry", () => {
  it("classifies a 401 stream start as an expired session, not a network drop", () => {
    // A tab left open past the access-token TTL used to fail this way with
    // no visible cause: the message vanished and the composer went idle.
    expect(classifyStreamError("Stream failed: 401", null)).toBe(
      "session_expired",
    );
    const described = describeCaughtStreamError(
      new Error("Stream failed: 401"),
    );
    expect(described.kind).toBe("session_expired");
    expect(described.message).toContain("session expired");
  });

  it("keeps a genuine connection drop classified as network", () => {
    expect(classifyStreamError("Failed to fetch", null)).toBe("network");
  });
});

describe("a workspace that has not connected its own AI", () => {
  const refusal = {
    detail: {
      code: "ai_not_configured",
      message:
        "Connect your own AI model provider in AI settings to use this feature.",
      capability: "AI model",
      settings_path: "/admin/ai",
    },
  };

  it("classifies the agent loop's error event by its code", () => {
    const sentence =
      "Connect your own embedding provider in AI settings to use this feature.";
    expect(classifyStreamError(sentence, sentence, "ai_not_configured")).toBe(
      "ai_not_configured",
    );
    expect(classifyStreamError(sentence, sentence)).toBe("internal");
  });

  it("keeps the server's sentence when the stream is refused at start", async () => {
    const error = await streamStartError(
      new Response(JSON.stringify(refusal), { status: 409 }),
    );
    expect(describeCaughtStreamError(error)).toEqual({
      message: refusal.detail.message,
      detail: null,
      kind: "ai_not_configured",
    });
  });

  it("leaves other start failures to the status classifier", async () => {
    const conflict = await streamStartError(
      new Response(JSON.stringify({ detail: "Busy" }), { status: 409 }),
    );
    const unavailable = await streamStartError(
      new Response("", { status: 503 }),
    );
    expect(describeCaughtStreamError(conflict).kind).toBe("internal");
    expect(describeCaughtStreamError(unavailable).kind).toBe("network");
  });
});

describe("a free workspace that used this month's AI", () => {
  const sentence =
    "Your free workspace used this month's AI. Connect your own AI key or upgrade to keep going.";

  it("classifies the agent loop's error event by its code", () => {
    expect(classifyStreamError(sentence, null, "free_ai_limit_reached")).toBe(
      "free_ai_limit_reached",
    );
    expect(STREAM_ERROR_TITLES.free_ai_limit_reached).toBeTruthy();
  });

  it.each([
    { code: "free_ai_limit_reached", message: sentence },
    {
      code: "free_limit_reached",
      resource: "ai",
      message: sentence,
      billing_url: "/admin/billing-usage",
      ai_settings_url: "/admin/ai",
    },
  ])(
    "keeps the server's sentence when the stream is refused at start ($code)",
    async (detail) => {
      const error = await streamStartError(
        new Response(JSON.stringify({ detail }), { status: 402 }),
      );
      expect(describeCaughtStreamError(error)).toEqual({
        message: sentence,
        detail: null,
        kind: "free_ai_limit_reached",
      });
    },
  );

  it("leaves other payment refusals to the status classifier", async () => {
    const storage = await streamStartError(
      new Response(
        JSON.stringify({
          detail: {
            code: "free_limit_reached",
            resource: "storage",
            message: "Out of storage.",
          },
        }),
        { status: 402 },
      ),
    );
    expect(describeCaughtStreamError(storage).kind).toBe("internal");
  });
});
