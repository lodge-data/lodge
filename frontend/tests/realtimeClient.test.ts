import { afterEach, describe, expect, it, vi } from "vitest";
import {
  createAssetRealtimeSession,
  scheduleRealtimeAuthRetry,
} from "../src/modules/realtime/client";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("createAssetRealtimeSession", () => {
  it("posts the shared realtime session payload", async () => {
    const response = {
      ws_url: "wss://app.example.org/realtime-collab",
      hocuspocus_name: "transform:t1:source_code",
      token: "token",
      expires_at: "2026-04-29T12:00:00Z",
      collab_document_id: "doc-1",
      mode: "write",
    };
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(response), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      createAssetRealtimeSession({
        assetKind: "transform",
        assetId: "t1",
        docKey: "source_code",
        mode: "write",
      }),
    ).resolves.toEqual(response);

    expect(fetchMock).toHaveBeenCalledWith(
      "/api/realtime/sessions",
      expect.objectContaining({
        method: "POST",
        credentials: "include",
        body: JSON.stringify({
          asset_kind: "transform",
          asset_id: "t1",
          doc_key: "source_code",
          mode: "write",
        }),
      }),
    );
  });
});

describe("scheduleRealtimeAuthRetry", () => {
  it("schedules a bounded retry with linear backoff", () => {
    vi.useFakeTimers();
    vi.stubGlobal("window", timerWindow());
    const retry = vi.fn();
    const fail = vi.fn();
    const abort = new AbortController();
    const retryCountRef = { current: 0 };

    scheduleRealtimeAuthRetry({
      retryCountRef,
      signal: abort.signal,
      isMounted: () => true,
      retry,
      fail,
    });

    expect(retryCountRef.current).toBe(1);
    expect(fail).not.toHaveBeenCalled();
    vi.advanceTimersByTime(499);
    expect(retry).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(retry).toHaveBeenCalledTimes(1);
  });

  it("does not retry after the session is aborted", () => {
    vi.useFakeTimers();
    vi.stubGlobal("window", timerWindow());
    const retry = vi.fn();
    const fail = vi.fn();
    const abort = new AbortController();

    scheduleRealtimeAuthRetry({
      retryCountRef: { current: 0 },
      signal: abort.signal,
      isMounted: () => true,
      retry,
      fail,
    });
    abort.abort();
    vi.advanceTimersByTime(500);

    expect(retry).not.toHaveBeenCalled();
    expect(fail).not.toHaveBeenCalled();
  });

  it("fails with the authentication reason after attempts are exhausted", () => {
    vi.useFakeTimers();
    vi.stubGlobal("window", timerWindow());
    const retry = vi.fn();
    const fail = vi.fn();

    scheduleRealtimeAuthRetry({
      retryCountRef: { current: 3 },
      signal: new AbortController().signal,
      isMounted: () => true,
      retry,
      fail,
      reason: "expired token",
    });

    expect(retry).not.toHaveBeenCalled();
    expect(fail).toHaveBeenCalledWith("expired token");
  });
});

function timerWindow() {
  return {
    setTimeout: globalThis.setTimeout.bind(globalThis),
  };
}
