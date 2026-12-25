import { afterEach, describe, expect, it, vi } from "vitest";

const { apiFetch, apiFetchArrayBuffer } = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  apiFetchArrayBuffer: vi.fn(),
}));
vi.mock("@/api/client", () => ({
  apiFetch,
  apiFetchArrayBuffer,
  apiFetchCachedArrayBufferResult: vi.fn(),
  ApiRequestError: class ApiRequestError extends Error {},
}));

import { reportApiAttempt } from "@/api/responseObserver";
import { attachAppDataBridge } from "./appDataBridge";
import { AppRpcTimingRecorder, rpcRouteKey, utf8ByteLength } from "./appRpcTiming";
import { AppTimingAggregator } from "./appTimingAggregator";
import { histogramIndex } from "./appTimingHistogram";

const ID = "a0000105-0000-4000-9000-000000000105";

describe("rpc route keys", () => {
  it("templates allowed api and binary routes", () => {
    expect(
      rpcRouteKey("api", { method: "GET", path: `/ontology/entities/${ID}`, query: { q: "jordan" } }),
    ).toBe("GET /ontology/entities/:id");
    expect(rpcRouteKey("api", { method: "POST", path: "/ontology/entities/page" })).toBe(
      "POST /ontology/entities/page",
    );
    expect(rpcRouteKey("apiBinary", { path: `/assets/entity/${ID}/avatar` })).toBe(
      "GET /assets/:kind/:id/avatar",
    );
  });

  it("never records a path the host would refuse", () => {
    expect(rpcRouteKey("api", { method: "GET", path: "/admin/users/jordan" })).toBe("RPC rejected");
    expect(rpcRouteKey("api", { method: "GET", path: `/ontology/entities/${ID}?id=${ID}` })).toBe(
      "RPC rejected",
    );
    expect(rpcRouteKey("api", "nonsense")).toBe("RPC rejected");
    expect(rpcRouteKey("apiBinary", { path: "/files/secret" })).toBe("RPC rejected");
  });

  it("names the non-http methods by a fixed word", () => {
    expect(rpcRouteKey("fetch", { url: "https://example.test/a?token=abc" })).toBe("RPC fetch");
    expect(rpcRouteKey("call", { name: "query_ontology", arguments: { name_query: "Jordan" } })).toBe(
      "RPC call",
    );
    expect(rpcRouteKey("somethingNew", {})).toBe("RPC other");
  });
});

describe("utf8ByteLength", () => {
  it("matches the encoder", () => {
    for (const text of ["", "abc", "café", "中文", "😀 grin", "aࠀb"]) {
      expect(utf8ByteLength(text)).toBe(new TextEncoder().encode(text).byteLength);
    }
  });
});

describe("recorder", () => {
  function clock() {
    let now = 0;
    return { tick: (ms: number) => (now += ms), now: () => now };
  }

  it("records the frame's wall time with the host's facts", () => {
    const time = clock();
    const aggregator = new AppTimingAggregator();
    const recorder = new AppRpcTimingRecorder(aggregator, time.now);
    const handle = recorder.start(1, "api", { method: "GET", path: `/ontology/entities/${ID}` });
    time.tick(40);
    handle.attempt({ status: 200, serverMs: 18 });
    handle.finish({ status: 200, bytes: 2_048 });
    recorder.frameTimed(1, 75);

    const route = aggregator.drain()?.routes["GET /ontology/entities/:id"];
    expect(route).toMatchObject({ count: 1, bytes: 2_048, wall_max_ms: 75, server_max_ms: 18, retried: 0 });
    expect(route?.wall_ms[histogramIndex(75)]).toBe(1);
  });

  it("marks a request retried when the transport made more than one attempt", () => {
    const aggregator = new AppTimingAggregator();
    const recorder = new AppRpcTimingRecorder(aggregator);
    const handle = recorder.start(2, "api", { method: "GET", path: "/network/graph" });
    handle.attempt({ status: 401, serverMs: null });
    handle.attempt({ status: 200, serverMs: 9 });
    handle.finish({ status: 200, bytes: 10 });
    recorder.frameTimed(2, 20);
    expect(aggregator.drain()?.routes["GET /network/graph"]).toMatchObject({
      retried: 1,
      errors: 0,
      server_count: 1,
    });
  });

  it("leaves out a request that waited on the person, not the system", () => {
    const aggregator = new AppTimingAggregator();
    const recorder = new AppRpcTimingRecorder(aggregator);
    const handle = recorder.start(3, "api", { method: "GET", path: "/network/graph" });
    handle.waitingOnPerson();
    handle.finish({ status: 200, bytes: 10 });
    recorder.frameTimed(3, 60_000);
    expect(aggregator.drain()).toBeNull();
  });

  it("falls back to the host's own time for requests the frame never reports", () => {
    const time = clock();
    const aggregator = new AppTimingAggregator();
    const recorder = new AppRpcTimingRecorder(aggregator, time.now);
    const handle = recorder.start(4, "fetch", {});
    time.tick(33);
    handle.finish({ status: 200, bytes: 5 });
    recorder.flushPending();
    expect(aggregator.drain()?.routes["RPC fetch"]).toMatchObject({ count: 1, wall_max_ms: 33 });
    recorder.frameTimed(4, 999);
    expect(aggregator.drain()).toBeNull();
  });

  it("ignores a frame report for a request it did not hold, or with a bad time", () => {
    const aggregator = new AppTimingAggregator();
    const recorder = new AppRpcTimingRecorder(aggregator, () => 0);
    recorder.frameTimed(99, 10);
    const handle = recorder.start(5, "call", {});
    handle.finish({ status: 200, bytes: 1 });
    recorder.frameTimed(5, "soon");
    expect(aggregator.drain()?.routes["RPC call"].count).toBe(1);
  });
});

describe("bridge timing", () => {
  const disposers: Array<() => void> = [];
  afterEach(() => {
    disposers.splice(0).forEach((dispose) => dispose());
    apiFetch.mockReset();
  });

  function connect(aggregator: AppTimingAggregator) {
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
        timing: aggregator,
      }),
    );
    return channel.port2;
  }

  function call(port: MessagePort, message: unknown): Promise<unknown> {
    return new Promise((resolve) => {
      port.onmessage = (event) => resolve(event.data);
      port.postMessage(message);
      port.start();
    });
  }

  it("records route template, status, server time, bytes and the frame's wall time", async () => {
    apiFetch.mockImplementation(async (_path: string, init: RequestInit) => {
      reportApiAttempt(
        init.signal,
        new Response("{}", { status: 200, headers: { "Server-Timing": "total;dur=14.2" } }),
      );
      return { entities: [{ name: "Jordan Smith" }] };
    });
    const aggregator = new AppTimingAggregator();
    const port = connect(aggregator);

    const response = await call(port, {
      type: "rpc",
      id: 7,
      method: "api",
      args: { method: "GET", path: `/ontology/entities/${ID}`, query: { q: "Jordan Smith" } },
    });
    expect(response).toMatchObject({ type: "rpc-result", id: 7 });
    port.postMessage({ type: "rpc-timing", id: 7, wallMs: 52 });
    await vi.waitFor(() => {
      const report = aggregator.drain();
      expect(report).not.toBeNull();
      const route = report?.routes["GET /ontology/entities/:id"];
      expect(route).toMatchObject({
        count: 1,
        errors: 0,
        server_count: 1,
        server_max_ms: 14,
        wall_max_ms: 52,
        bytes: new TextEncoder().encode(JSON.stringify({ entities: [{ name: "Jordan Smith" }] })).byteLength,
      });
      expect(JSON.stringify(report)).not.toContain("Jordan");
      expect(JSON.stringify(report)).not.toContain(ID);
    });
  });

  it("records a failed request with its status and no body", async () => {
    apiFetch.mockImplementation(async (_path: string, init: RequestInit) => {
      reportApiAttempt(init.signal, new Response("secret detail", { status: 503 }));
      throw { status: 503, message: "busy", detail: "secret detail" };
    });
    const aggregator = new AppTimingAggregator();
    const port = connect(aggregator);

    await call(port, {
      type: "rpc",
      id: 8,
      method: "api",
      args: { method: "GET", path: "/network/graph" },
    });
    port.postMessage({ type: "rpc-timing", id: 8, wallMs: 12 });
    await vi.waitFor(() => {
      const report = aggregator.drain();
      expect(report?.routes["GET /network/graph"]).toMatchObject({
        count: 1,
        errors: 1,
        throttled: 1,
      });
      expect(JSON.stringify(report)).not.toContain("secret");
    });
  });

  it("collects screen marks and vitals from the frame, without double counting", async () => {
    const aggregator = new AppTimingAggregator();
    const port = connect(aggregator);
    port.postMessage({ type: "app-timing", kind: "screen", name: "Roster", ms: 640 });
    port.postMessage({ type: "app-timing", kind: "screen", name: `Roster ${ID}`, ms: 10 });
    const vitals = { type: "app-timing", kind: "vitals", appStartMs: 80, firstRenderMs: 300, longTaskMs: 100, longTaskCount: 2 };
    port.postMessage(vitals);
    port.postMessage(vitals);
    port.postMessage({ ...vitals, longTaskMs: 250, longTaskCount: 3 });
    port.postMessage({ ...vitals, longTaskMs: 50, longTaskCount: 1 });
    port.start();
    await vi.waitFor(() => {
      const report = aggregator.drain();
      expect(report?.screens.Roster).toMatchObject({ count: 1, max_ms: 640 });
      expect(report?.screens.unnamed.count).toBe(1);
      expect(report?.vitals).toMatchObject({
        long_task_ms: 250,
        long_task_count: 3,
        first_render: { count: 1 },
        app_start: { count: 1 },
      });
    });
  });

  it("records nothing and still serves requests when timing is off", async () => {
    apiFetch.mockResolvedValue({ ok: true });
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({ port: channel.port1, projectId: "project-1", onEvent: vi.fn() }),
    );
    const response = await call(channel.port2, {
      type: "rpc",
      id: 1,
      method: "api",
      args: { method: "GET", path: "/network/graph" },
    });
    expect(response).toMatchObject({ result: { ok: true } });
  });
});
