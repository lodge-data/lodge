import { describe, expect, it, vi } from "vitest";

import { AppRpcReadCache } from "./appRpcReadCache";

describe("AppRpcReadCache", () => {
  it("coalesces identical in-flight reads regardless of option order", async () => {
    let resolveLoad: (value: unknown) => void = () => {};
    const load = vi.fn(
      () =>
        new Promise((resolve) => {
          resolveLoad = resolve;
        }),
    );
    const cache = new AppRpcReadCache();

    const first = cache.run(
      "api",
      { path: "/ontology/entities/one", query: { depth: 2 } },
      load,
    );
    const second = cache.run(
      "api",
      { query: { depth: 2 }, path: "/ontology/entities/one" },
      load,
    );

    expect(load).toHaveBeenCalledTimes(1);
    resolveLoad({ id: "one" });
    await expect(first).resolves.toEqual({ id: "one" });
    await expect(second).resolves.toEqual({ id: "one" });
  });

  it("serves a bounded settled read until its ttl expires", async () => {
    let now = 1_000;
    const cache = new AppRpcReadCache(() => now, 100, 1_024, 4);
    const load = vi.fn().mockResolvedValue({ value: 1 });

    const args = {
      path: "/network/entity/one/timeseries-snapshot",
      query: { as_of: "2025" },
    };
    await cache.run("api", args, load);
    await cache.run("api", args, load);
    expect(load).toHaveBeenCalledTimes(1);

    now = 1_101;
    await cache.run("api", args, load);
    expect(load).toHaveBeenCalledTimes(2);
  });

  it("does not cache writes or oversized values", async () => {
    const cache = new AppRpcReadCache(() => 0, 100, 8, 4);
    const write = vi.fn().mockResolvedValue({ ok: true });
    const largeRead = vi.fn().mockResolvedValue({ value: "too large" });

    await cache.run("applyOperation", {}, write);
    await cache.run("applyOperation", {}, write);
    await cache.run("listEntities", {}, largeRead);
    await cache.run("listEntities", {}, largeRead);

    expect(write).toHaveBeenCalledTimes(2);
    expect(largeRead).toHaveBeenCalledTimes(2);
  });

  it("reloads a settled live-state read instead of reusing it", async () => {
    const cache = new AppRpcReadCache(() => 0, 10_000, 1_024, 8);
    const paths = [
      "/ontology/operation-runs",
      "/ontology/operation-runs/run-1",
      "/ontology/operation-runs/run-1/events",
      "/projects/p/pipeline-runs/run-1",
      "/projects/p/files/upload/sessions/s",
      "/tables/ca000000-0000-4000-8000-000000000001/live-source-row",
      "/projects/current/files/ca000000-0000-4000-8000-000000000002/storyboard",
    ];

    for (const path of paths) {
      const load = vi
        .fn()
        .mockResolvedValueOnce({ status: "executing" })
        .mockResolvedValueOnce({ status: "succeeded" });
      await cache.run("api", { path }, load);
      await expect(cache.run("api", { path }, load)).resolves.toEqual({
        status: "succeeded",
      });
    }
  });

  it("shares one in-flight live-state read between identical callers", async () => {
    let resolveLoad: (value: unknown) => void = () => {};
    const load = vi.fn(
      () =>
        new Promise((resolve) => {
          resolveLoad = resolve;
        }),
    );
    const cache = new AppRpcReadCache(() => 0, 10_000, 1_024, 8);
    const events = { path: "/ontology/operation-runs/run-1/events" };

    const first = cache.run("api", events, load);
    const second = cache.run("api", events, load);
    resolveLoad([{ kind: "succeeded" }]);

    expect(load).toHaveBeenCalledTimes(1);
    await expect(second).resolves.toBe(await first);
  });

  it("bounds distinct in-flight cache keys", () => {
    const cache = new AppRpcReadCache(() => 0, 100, 1_024, 1);
    const load = vi.fn(() => new Promise(() => {}));

    void cache.run("listEntities", { offset: 0 }, load);
    void cache.run("listEntities", { offset: 1 }, load);
    void cache.run("listEntities", { offset: 0 }, load);

    expect(load).toHaveBeenCalledTimes(3);
  });

  it("drops cached reads when explicitly cleared", async () => {
    const cache = new AppRpcReadCache();
    const load = vi.fn().mockResolvedValue({ value: 1 });

    await cache.run("listEntities", {}, load);
    cache.clear();
    await cache.run("listEntities", {}, load);

    expect(load).toHaveBeenCalledTimes(2);
  });

  it("caches viewer identity reads within ttl", async () => {
    const now = 1_000;
    const cache = new AppRpcReadCache(() => now, 1_000, 4_096, 4);
    const load = vi.fn().mockResolvedValue({ user_id: "u1", role: "admin" });

    const first = await cache.run("viewer", {}, load);
    const second = await cache.run("viewer", {}, load);
    expect(load).toHaveBeenCalledTimes(1);
    expect(second).toEqual(first);
  });
});
