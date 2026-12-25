import { afterEach, describe, expect, it, vi } from "vitest";

const { apiFetchStream } = vi.hoisted(() => ({ apiFetchStream: vi.fn() }));

vi.mock("@/api/client", () => ({ apiFetchStream }));

import { waitForCheckpointContinuation } from "./researchCheckpointContinuation";

afterEach(() => {
  vi.useRealTimers();
  apiFetchStream.mockReset();
});

describe("checkpoint continuation attachment", () => {
  it("waits through the ownership handoff and returns the successor stream", async () => {
    vi.useFakeTimers();
    const successor = new Response("event: done\ndata: {}\n\n", { status: 200 });
    apiFetchStream
      .mockResolvedValueOnce(new Response(null, { status: 404 }))
      .mockResolvedValueOnce(successor);

    const waiting = waitForCheckpointContinuation(
      "conversation-1",
      new AbortController().signal,
    );
    await vi.advanceTimersByTimeAsync(250);

    await expect(waiting).resolves.toBe(successor);
    expect(apiFetchStream).toHaveBeenCalledTimes(2);
  });

  it("stops polling when the operator cancels during the handoff", async () => {
    vi.useFakeTimers();
    apiFetchStream.mockResolvedValue(new Response(null, { status: 404 }));
    const controller = new AbortController();

    const waiting = waitForCheckpointContinuation(
      "conversation-1",
      controller.signal,
    );
    await Promise.resolve();
    controller.abort();

    await expect(waiting).rejects.toMatchObject({ name: "AbortError" });
    expect(apiFetchStream).toHaveBeenCalledOnce();
  });
});
