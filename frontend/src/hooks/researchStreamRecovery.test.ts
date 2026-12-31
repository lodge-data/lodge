import { afterEach, describe, expect, it, vi } from "vitest";

const { apiFetch, apiFetchStream } = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  apiFetchStream: vi.fn(),
}));

vi.mock("@/api/client", () => ({ apiFetch, apiFetchStream }));

import { StreamClosedEarlyError } from "./researchStreamPump";
import {
  findLiveRun,
  isDroppedStream,
  RECONNECT_DELAYS_MS,
  recoverDroppedRun,
} from "./researchStreamRecovery";

const savedTurn = [{ id: "m1", role: "user", content: "q", metadata_json: null }];
const finishedTurn = [
  ...savedTurn,
  { id: "m2", role: "assistant", content: "answer", metadata_json: null },
];

function liveStream(): Response {
  return new Response("event: done\ndata: {}\n\n", { status: 200 });
}

afterEach(() => {
  vi.useRealTimers();
  apiFetch.mockReset();
  apiFetchStream.mockReset();
});

describe("recovering a dropped run stream", () => {
  it("tails a run that outlived the connection, with the transcript read first", async () => {
    vi.useFakeTimers();
    const stream = liveStream();
    apiFetch.mockResolvedValue(savedTurn);
    apiFetchStream.mockResolvedValue(stream);

    const recovering = recoverDroppedRun("c1", new AbortController().signal);
    await vi.advanceTimersByTimeAsync(RECONNECT_DELAYS_MS[0]);

    await expect(recovering).resolves.toEqual({
      kind: "live",
      transcript: savedTurn,
      stream,
    });
    expect(apiFetchStream).toHaveBeenCalledWith(
      "/research/stream/c1/attach",
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
  });

  it("rereads the transcript when the run already ended", async () => {
    vi.useFakeTimers();
    apiFetch.mockResolvedValueOnce(savedTurn).mockResolvedValueOnce(finishedTurn);
    apiFetchStream.mockResolvedValue(new Response(null, { status: 404 }));

    const recovering = recoverDroppedRun("c1", new AbortController().signal);
    await vi.advanceTimersByTimeAsync(RECONNECT_DELAYS_MS[0]);

    await expect(recovering).resolves.toEqual({
      kind: "ended",
      transcript: finishedTurn,
    });
  });

  it("keeps trying while the server restarts", async () => {
    vi.useFakeTimers();
    const stream = liveStream();
    apiFetch
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValue(savedTurn);
    apiFetchStream
      .mockResolvedValueOnce(new Response(null, { status: 502 }))
      .mockResolvedValueOnce(stream);

    const recovering = recoverDroppedRun("c1", new AbortController().signal);
    await vi.advanceTimersByTimeAsync(
      RECONNECT_DELAYS_MS[0] + RECONNECT_DELAYS_MS[1] + RECONNECT_DELAYS_MS[2],
    );

    await expect(recovering).resolves.toMatchObject({ kind: "live", stream });
    expect(apiFetchStream).toHaveBeenCalledTimes(2);
  });

  it("gives up once the reconnect budget runs out", async () => {
    vi.useFakeTimers();
    apiFetch.mockRejectedValue(new TypeError("Failed to fetch"));

    const recovering = recoverDroppedRun("c1", new AbortController().signal);
    await vi.advanceTimersByTimeAsync(
      RECONNECT_DELAYS_MS.reduce((sum, delay) => sum + delay, 0),
    );

    await expect(recovering).resolves.toBeNull();
    expect(apiFetch).toHaveBeenCalledTimes(RECONNECT_DELAYS_MS.length);
  });

  it("stops at once when the attach is refused", async () => {
    vi.useFakeTimers();
    apiFetch.mockResolvedValue(savedTurn);
    apiFetchStream.mockResolvedValue(new Response(null, { status: 403 }));

    const recovering = recoverDroppedRun("c1", new AbortController().signal);
    await vi.advanceTimersByTimeAsync(RECONNECT_DELAYS_MS[0]);

    await expect(recovering).resolves.toBeNull();
    expect(apiFetchStream).toHaveBeenCalledOnce();
  });

  it("stops when the operator cancels while it waits", async () => {
    vi.useFakeTimers();
    const controller = new AbortController();

    const recovering = recoverDroppedRun("c1", controller.signal);
    controller.abort();

    await expect(recovering).rejects.toMatchObject({ name: "AbortError" });
    expect(apiFetch).not.toHaveBeenCalled();
  });
});

describe("finding the run a new message was refused over", () => {
  it("looks again after a network blip", async () => {
    vi.useFakeTimers();
    const stream = liveStream();
    apiFetch.mockRejectedValueOnce(new TypeError("Failed to fetch")).mockResolvedValue(savedTurn);
    apiFetchStream.mockResolvedValue(stream);
    const finding = findLiveRun("c1", new AbortController().signal);
    await vi.advanceTimersByTimeAsync(1_000);
    await expect(finding).resolves.toEqual({ transcript: savedTurn, stream });
  });

  it("does not wait when there is no run", async () => {
    apiFetch.mockResolvedValue(savedTurn);
    apiFetchStream.mockResolvedValue(new Response(null, { status: 404 }));
    await expect(findLiveRun("c1", new AbortController().signal)).resolves.toBeNull();
    expect(apiFetchStream).toHaveBeenCalledOnce();
  });
});

describe("telling a dropped stream from a failed run", () => {
  it("counts an early close and network failures as drops, nothing else", () => {
    expect(isDroppedStream(new StreamClosedEarlyError())).toBe(true);
    expect(isDroppedStream(new TypeError("Failed to fetch"))).toBe(true);
    expect(isDroppedStream(new DOMException("Aborted", "AbortError"))).toBe(false);
    expect(isDroppedStream(new Error("Stream failed: 401"))).toBe(false);
  });
});
