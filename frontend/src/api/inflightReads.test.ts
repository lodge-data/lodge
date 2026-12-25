import { describe, expect, it, vi } from "vitest";

import { runCoalescedGet } from "./inflightReads";

/** A read that settles only when the shared signal aborts or the test resolves it. */
function pendingRead() {
  const resolvers: ((value: string) => void)[] = [];
  const start = vi.fn(
    (shared: AbortSignal) =>
      new Promise<string>((resolve, reject) => {
        resolvers.push(resolve);
        shared.addEventListener("abort", () => reject(shared.reason), { once: true });
      }),
  );
  return { start, resolve: (index: number, value: string) => resolvers[index](value) };
}

describe("runCoalescedGet", () => {
  it("shares one request between concurrent callers", async () => {
    const read = pendingRead();
    const first = runCoalescedGet("/shared", undefined, read.start);
    const second = runCoalescedGet("/shared", undefined, read.start);

    read.resolve(0, "answer");

    await expect(first).resolves.toBe("answer");
    await expect(second).resolves.toBe("answer");
    expect(read.start).toHaveBeenCalledTimes(1);
  });

  it("starts a fresh request for a caller that arrives after every earlier caller aborted", async () => {
    const read = pendingRead();
    const unmounted = new AbortController();
    const first = runCoalescedGet("/remount", unmounted.signal, read.start);
    unmounted.abort();

    // The remounted caller arrives before the abandoned request has settled.
    const second = runCoalescedGet("/remount", new AbortController().signal, read.start);
    read.resolve(1, "fresh");

    await expect(first).rejects.toBeDefined();
    await expect(second).resolves.toBe("fresh");
    expect(read.start).toHaveBeenCalledTimes(2);
  });
});
