import { afterEach, describe, expect, it, vi } from "vitest";

import {
  operationalMapInvalidationEpoch,
  operationalMapStreamInternals,
  type OperationalMapLiveStatus,
} from "./useOperationalMapLive";

describe("operational map stream parsing", () => {
  it("advances live time to the later of receipt and durable recording", () => {
    expect(
      operationalMapInvalidationEpoch("2026-08-12T02:00:00.250Z", 1_786_500_000),
    ).toBe(1_786_500_001);
    expect(operationalMapInvalidationEpoch("invalid", 1_800_000_000)).toBe(
      1_800_000_000,
    );
  });

  it("parses complete invalidations and rejects unknown topics", () => {
    expect(
      operationalMapStreamInternals.parseInvalidation(
        JSON.stringify({
          cursor: "cursor-2",
          topics: ["states", "incidents"],
          recorded_at: "2026-08-12T02:00:00Z",
        }),
      ),
    ).toEqual({
      cursor: "cursor-2",
      topics: ["states", "incidents"],
      recorded_at: "2026-08-12T02:00:00Z",
    });
    expect(
      operationalMapStreamInternals.parseInvalidation(
        JSON.stringify({
          cursor: "cursor-3",
          topics: ["secret_entity_payload"],
          recorded_at: "2026-08-12T02:00:01Z",
        }),
      ),
    ).toBeNull();
    expect(
      operationalMapStreamInternals.parseInvalidation(
        JSON.stringify({
          cursor: "cursor-4",
          topics: ["workspace"],
          recorded_at: "2026-08-12T02:00:02Z",
        }),
      ),
    ).toMatchObject({ topics: ["workspace"] });
    expect(
      operationalMapStreamInternals.parseInvalidation(
        JSON.stringify({
          cursor: "cursor-5",
          topics: ["spatial"],
          recorded_at: "2026-08-12T02:00:03Z",
        }),
      ),
    ).toMatchObject({ topics: ["spatial"] });
  });

  it("parses fragmented SSE blocks without losing the durable cursor", async () => {
    const encoder = new TextEncoder();
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          encoder.encode('id: one\nevent: ready\ndata: {"cursor":"one"}\n'),
        );
        controller.enqueue(
          encoder.encode(
            '\nid: two\nevent: operational-map\ndata: {"cursor":"two","topics":["tracks"],"recorded_at":"2026-08-12T02:00:00Z"}\n\n',
          ),
        );
        controller.close();
      },
    });
    const received = vi.fn();

    await operationalMapStreamInternals.readOperationalMapStream(
      stream,
      received,
    );

    expect(received).toHaveBeenNthCalledWith(1, "ready", '{"cursor":"one"}');
    expect(received).toHaveBeenNthCalledWith(
      2,
      "operational-map",
      '{"cursor":"two","topics":["tracks"],"recorded_at":"2026-08-12T02:00:00Z"}',
    );
  });
});

describe("operational map stream lifecycle", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  const READY = 'id: c1\nevent: ready\ndata: {"cursor":"c1"}\n\n';

  function sse(text: string, close: boolean, signal?: AbortSignal): Response {
    const encoder = new TextEncoder();
    return new Response(
      new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(encoder.encode(text));
          if (close) controller.close();
          signal?.addEventListener("abort", () => controller.error(new Error("aborted")));
        },
      }),
      { headers: { "Content-Type": "text/event-stream" } },
    );
  }

  function follow(fetchMock: ReturnType<typeof vi.fn>, cursorKey: string) {
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();
    const statuses: OperationalMapLiveStatus[] = [];
    const done = operationalMapStreamInternals.followOperationalMapStream({
      projectId: "project-1",
      cursorKey,
      signal: controller.signal,
      setStatus: (status) => statuses.push(status),
      queue: () => undefined,
    });
    return { controller, statuses, done };
  }

  it("resumes a bounded stream from its cursor without leaving live", async () => {
    let now = 1_000_000;
    vi.spyOn(Date, "now").mockImplementation(() => now);
    let release: () => void = () => undefined;
    const secondOpened = new Promise<void>((resolve) => {
      release = resolve;
    });
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(async () => {
        // The server ends this stream cleanly after its bound.
        const encoder = new TextEncoder();
        return new Response(
          new ReadableStream<Uint8Array>({
            start(controller) {
              controller.enqueue(encoder.encode(READY));
              setTimeout(() => {
                now += 25_000;
                controller.close();
              }, 0);
            },
          }),
        );
      })
      .mockImplementation(async (_url: string, init: RequestInit) => {
        release();
        return sse(READY, false, init.signal ?? undefined);
      });
    const { controller, statuses, done } = follow(fetchMock, "cursor-resume");

    await secondOpened;
    expect(String(fetchMock.mock.calls[1][0])).toContain("after=c1");
    controller.abort();
    await done;
    expect(statuses[0]).toBe("connecting");
    expect(statuses.slice(statuses.indexOf("live"))).not.toContain("reconnecting");
  });

  it("backs off after a stream that ended at once", async () => {
    vi.spyOn(Date, "now").mockReturnValue(1_000_000);
    let opened = 0;
    const fetchMock = vi.fn(async () => {
      opened += 1;
      return sse(READY, true);
    });
    const { controller, statuses, done } = follow(fetchMock, "cursor-backoff");
    await vi.waitFor(() => expect(opened).toBeGreaterThanOrEqual(2));
    controller.abort();
    await done;
    expect(statuses).toContain("reconnecting");
  });

  it("stops on a refusal instead of retrying it", async () => {
    const fetchMock = vi.fn(async () => new Response(null, { status: 404 }));
    const { statuses, done } = follow(fetchMock, "cursor-refused");
    await done;
    expect(statuses.at(-1)).toBe("failed");
    expect(fetchMock).toHaveBeenCalledOnce();
  });
});
