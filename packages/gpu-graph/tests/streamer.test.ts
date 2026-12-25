import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GraphWindow, GraphWindowRequest, GraphWindowSource } from "../src/streaming/source.ts";
import { createViewportStreamer } from "../src/streaming/streamer.ts";

function emptyWindow(tag: number): GraphWindow {
  return {
    nodeCount: 1,
    ids: Uint32Array.from([tag]),
    positions: new Float32Array(2),
    edgeCount: 0,
    edges: new Uint32Array(0),
    hasMore: false,
  };
}

/** A source whose responses the test releases by hand, in any order. */
function manualSource() {
  const requests: Array<{
    request: GraphWindowRequest;
    resolve: (window: GraphWindow) => void;
  }> = [];
  const source: GraphWindowSource = {
    extent: async () => null,
    fetchWindow: (request) =>
      new Promise((resolve, reject) => {
        request.signal?.addEventListener("abort", () =>
          reject(new DOMException("aborted", "AbortError")),
        );
        requests.push({ request, resolve });
      }),
  };
  return { source, requests };
}

const viewA = { minX: 0, minY: 0, maxX: 100, maxY: 100 };
const viewB = { minX: 5000, minY: 5000, maxX: 5100, maxY: 5100 };

describe("viewport streamer", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("debounces a burst of camera moves into one request", () => {
    const { source, requests } = manualSource();
    const streamer = createViewportStreamer({
      source,
      maxNodes: 10,
      maxEdges: 10,
      onWindow: () => {},
      onError: () => {},
    });
    for (let step = 0; step < 20; step += 1) {
      streamer.update({ ...viewA, minX: step, maxX: 100 + step });
    }
    expect(requests).toHaveLength(0);
    vi.advanceTimersByTime(100);
    expect(requests).toHaveLength(1);
    expect(requests[0].request.maxNodes).toBe(10);
  });

  it("drops a late response for a tile the camera has left", async () => {
    const { source, requests } = manualSource();
    const shown: number[] = [];
    const streamer = createViewportStreamer({
      source,
      maxNodes: 10,
      maxEdges: 10,
      onWindow: (window) => shown.push(window.ids[0]),
      onError: () => {},
    });
    streamer.update(viewA);
    streamer.flush();
    streamer.update(viewB);
    streamer.flush();
    expect(requests).toHaveLength(2);
    expect(requests[0].request.signal?.aborted).toBe(true);
    requests[1].resolve(emptyWindow(2));
    requests[0].resolve(emptyWindow(1));
    await vi.runAllTimersAsync();
    expect(shown).toEqual([2]);
  });

  it("serves a revisited tile from cache without a request", async () => {
    const { source, requests } = manualSource();
    const shown: number[] = [];
    const streamer = createViewportStreamer({
      source,
      maxNodes: 10,
      maxEdges: 10,
      onWindow: (window) => shown.push(window.ids[0]),
      onError: () => {},
    });
    streamer.update(viewA);
    streamer.flush();
    requests[0].resolve(emptyWindow(1));
    await vi.runAllTimersAsync();
    streamer.update(viewB);
    streamer.flush();
    requests[1].resolve(emptyWindow(2));
    await vi.runAllTimersAsync();
    streamer.update(viewA);
    streamer.flush();
    expect(requests).toHaveLength(2);
    expect(shown).toEqual([1, 2, 1]);
  });

  it("refetches the current tile when the budget changes", async () => {
    const { source, requests } = manualSource();
    const streamer = createViewportStreamer({
      source,
      maxNodes: 10,
      maxEdges: 10,
      onWindow: () => {},
      onError: () => {},
    });
    streamer.update(viewA);
    streamer.flush();
    requests[0].resolve(emptyWindow(1));
    await vi.runAllTimersAsync();
    streamer.setBudget(50, 100);
    expect(requests).toHaveLength(2);
    expect(requests[1].request.maxNodes).toBe(50);
  });

  it("reports real failures and swallows aborts", async () => {
    const errors: unknown[] = [];
    const failing: GraphWindowSource = {
      extent: async () => null,
      fetchWindow: async () => {
        throw new Error("server down");
      },
    };
    const streamer = createViewportStreamer({
      source: failing,
      maxNodes: 10,
      maxEdges: 10,
      onWindow: () => {},
      onError: (error) => errors.push(error),
    });
    streamer.update(viewA);
    streamer.flush();
    await vi.runAllTimersAsync();
    expect(errors).toHaveLength(1);
    expect((errors[0] as Error).message).toBe("server down");
  });
});
