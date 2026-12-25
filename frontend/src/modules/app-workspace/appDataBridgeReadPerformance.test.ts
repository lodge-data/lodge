import { afterEach, describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => ({ apiFetch }));

import { attachAppDataBridge } from "./appDataBridge";
import { isAppApiWriteRequest } from "./appApiProxyBridge";
import { AppRpcReadCache } from "./appRpcReadCache";

function request(port: MessagePort, message: unknown): Promise<unknown> {
  return new Promise((resolve) => {
    port.onmessage = (event) => resolve(event.data);
    port.postMessage(message);
    port.start();
  });
}

describe("app data bridge read performance", () => {
  const disposers: Array<() => void> = [];
  afterEach(() => {
    disposers.splice(0).forEach((dispose) => dispose());
    apiFetch.mockReset();
  });

  it("classifies every cache-invalidating ontology mutation", () => {
    const RUN = "a0000123-0000-4000-8000-000000000123";
    const write = (method: string, path: string) =>
      isAppApiWriteRequest({ method, path });

    expect(write("POST", "/ontology/operation-runs")).toBe(true);
    expect(write("POST", `/ontology/operation-runs/${RUN}/execute`)).toBe(true);
    expect(write("PATCH", `/ontology/operation-runs/${RUN}/parameters`)).toBe(
      true,
    );
    expect(
      write("PATCH", `/ontology/operation-runs/${RUN}/target-properties`),
    ).toBe(true);

    // Reads must not clear the cache, and neither must a shape the route
    // table does not recognise -- a bogus path is rejected by the dispatcher,
    // not treated as a mutation.
    expect(
      write("GET", "/ontology/entities/a0000123-0000-4000-8000-000000000123"),
    ).toBe(false);
    expect(write("GET", "/ontology/entities/page")).toBe(false);
    expect(write("POST", "/ontology/operation-runs/not-a-uuid/execute")).toBe(
      false,
    );
    expect(isAppApiWriteRequest(null)).toBe(false);
  });

  it("reuses short-lived reads and supports an explicit refresh", async () => {
    apiFetch.mockResolvedValue({ items: [{ id: "one" }] });
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
      }),
    );

    for (const id of [101, 102]) {
      await request(channel.port2, {
        type: "rpc",
        id,
        method: "api",
        args: {
          method: "GET",
          path: "/ontology/entities/page",
          query: { view: "summary" },
        },
      });
    }
    expect(apiFetch).toHaveBeenCalledTimes(1);

    await request(channel.port2, {
      type: "rpc",
      id: 103,
      method: "refreshData",
      args: {},
    });
    await request(channel.port2, {
      type: "rpc",
      id: 104,
      method: "api",
      args: {
        method: "GET",
        path: "/ontology/entities/page",
        query: { view: "summary" },
      },
    });
    expect(apiFetch).toHaveBeenCalledTimes(2);
  });

  it("queues distinct data reads instead of rejecting a burst", async () => {
    const pending: Array<(value: unknown[]) => void> = [];
    apiFetch.mockImplementation(
      () => new Promise<unknown[]>((resolve) => pending.push(resolve)),
    );
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
      }),
    );
    const responses: unknown[] = [];
    channel.port2.onmessage = (event) => responses.push(event.data);
    channel.port2.start();

    for (let id = 1; id <= 9; id += 1) {
      channel.port2.postMessage({
        type: "rpc",
        id,
        method: "api",
        args: {
          method: "GET",
          path: "/ontology/entities/page",
          query: { offset: id },
        },
      });
    }

    await vi.waitFor(() => expect(apiFetch).toHaveBeenCalledTimes(8));
    expect(responses).toEqual([]);

    pending.shift()?.([]);
    await vi.waitFor(() => expect(apiFetch).toHaveBeenCalledTimes(9));
    pending.splice(0).forEach((resolve) => resolve([]));
    await vi.waitFor(() => expect(responses).toHaveLength(9));
    expect(responses).not.toContainEqual(
      expect.objectContaining({ error: expect.anything() }),
    );
  });

  it("answers a cached read immediately even when all queue slots are busy", async () => {
    const pending: Array<(value: unknown) => void> = [];
    apiFetch.mockImplementation((path: string) => {
      if (path.includes("cached=1")) {
        return Promise.resolve({ items: [{ id: "warm" }] });
      }
      return new Promise((resolve) => pending.push(resolve));
    });
    const channel = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: channel.port1,
        projectId: "project-1",
        onEvent: vi.fn(),
      }),
    );

    // Prime the read cache once.
    const warmArgs = {
      method: "GET",
      path: "/ontology/entities/page",
      query: { cached: 1 },
    };
    await request(channel.port2, {
      type: "rpc",
      id: 1,
      method: "api",
      args: warmArgs,
    });

    // Occupy all 8 concurrency slots with slow uncached reads.
    const responses: Array<{ id?: number; result?: unknown }> = [];
    channel.port2.onmessage = (event) => responses.push(event.data);
    channel.port2.start();
    for (let id = 2; id <= 9; id += 1) {
      channel.port2.postMessage({
        type: "rpc",
        id,
        method: "api",
        args: {
          method: "GET",
          path: "/ontology/entities/page",
          query: { offset: id },
        },
      });
    }
    await vi.waitFor(() => expect(pending).toHaveLength(8));

    // A cache hit must resolve immediately without waiting behind the 8 slow reads.
    channel.port2.postMessage({
      type: "rpc",
      id: 99,
      method: "api",
      args: warmArgs,
    });
    await vi.waitFor(() =>
      expect(responses).toContainEqual(
        expect.objectContaining({ id: 99, result: { items: [{ id: "warm" }] } }),
      ),
    );
    expect(apiFetch).toHaveBeenCalledTimes(9);

    pending.splice(0).forEach((resolve) => resolve({ items: [] }));
  });

  it("preserves a scope-validated shared cache across remounts and mount-time refreshData", async () => {
    let scopeVersion = 1;
    const sharedCache = new AppRpcReadCache(
      Date.now,
      10_000,
      16 * 1024 * 1024,
      64,
      () => scopeVersion,
    );
    apiFetch.mockResolvedValue({ items: [{ id: "cached-row" }] });

    const pageReq = {
      type: "rpc",
      id: 1,
      method: "api",
      args: {
        method: "GET",
        path: "/ontology/entities/page",
        query: { entity_type: "task" },
      },
    };

    // First mount primes the shared cache.
    const ch1 = new MessageChannel();
    const dispose1 = attachAppDataBridge({
      port: ch1.port1,
      projectId: "project-1",
      readCache: sharedCache,
      onEvent: vi.fn(),
    });
    await request(ch1.port2, pageReq);
    expect(apiFetch).toHaveBeenCalledTimes(1);
    dispose1();

    // Second mount (tab switch): a mount-time refreshData() before the first
    // read must not evict the scope-valid cache; a post-read refreshData() must.
    const ch2 = new MessageChannel();
    disposers.push(
      attachAppDataBridge({
        port: ch2.port1,
        projectId: "project-1",
        readCache: sharedCache,
        onEvent: vi.fn(),
      }),
    );
    await request(ch2.port2, { type: "rpc", id: 2, method: "refreshData", args: {} });
    await request(ch2.port2, { ...pageReq, id: 3 });
    expect(apiFetch).toHaveBeenCalledTimes(1);

    // Explicit post-read refreshData() clears the shared cache.
    await request(ch2.port2, { type: "rpc", id: 4, method: "refreshData", args: {} });
    await request(ch2.port2, { ...pageReq, id: 5 });
    expect(apiFetch).toHaveBeenCalledTimes(2);

    // Scope change (write/branch/view-as/logout) invalidates immediately.
    scopeVersion = 2;
    await request(ch2.port2, { ...pageReq, id: 6 });
    expect(apiFetch).toHaveBeenCalledTimes(3);
  });
});
