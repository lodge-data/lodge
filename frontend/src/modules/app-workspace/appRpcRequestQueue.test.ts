import { describe, expect, it } from "vitest";

import { AppRpcRequestQueue } from "./appRpcRequestQueue";

describe("AppRpcRequestQueue", () => {
  it("queues excess media work without blocking operational data", async () => {
    const queue = new AppRpcRequestQueue();
    const releases = await Promise.all(
      Array.from({ length: 4 }, () => queue.acquire("getEntityAvatar")),
    );
    let queuedStarted = false;
    const queued = queue.acquire("getEntityAvatar").then((release) => {
      queuedStarted = true;
      return release;
    });

    expect(releases.every(Boolean)).toBe(true);
    expect(queuedStarted).toBe(false);
    expect(await queue.acquire("listEntities")).toBeTypeOf("function");

    releases[0]?.();
    expect(await queued).toBeTypeOf("function");
  });

  it("does not impose a per-minute request budget", async () => {
    const queue = new AppRpcRequestQueue();
    for (let request = 0; request < 500; request += 1) {
      const release = await queue.acquire("listEntities");
      release?.();
    }

    expect(await queue.acquire("listEntities")).toBeTypeOf("function");
  });

  it("cancels queued work when the bridge closes", async () => {
    const queue = new AppRpcRequestQueue();
    const releases = await Promise.all(
      Array.from({ length: 8 }, () => queue.acquire("listEntities")),
    );
    const queued = queue.acquire("listEntities");

    queue.close();

    expect(await queued).toBeNull();
    expect(await queue.acquire("listEntities")).toBeNull();
    releases.forEach((release) => release?.());
  });

  it("bounds queued work from a runaway app", async () => {
    const queue = new AppRpcRequestQueue();
    const releases = await Promise.all(
      Array.from({ length: 8 }, () => queue.acquire("listEntities")),
    );
    const queued = Array.from({ length: 1_000 }, () =>
      queue.acquire("listEntities"),
    );

    expect(await queue.acquire("listEntities")).toBeNull();

    queue.close();
    expect(await Promise.all(queued)).toEqual(Array(1_000).fill(null));
    releases.forEach((release) => release?.());
  });
});
