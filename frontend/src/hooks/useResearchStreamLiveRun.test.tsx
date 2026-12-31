// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";

const { apiFetch, apiFetchStream } = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  apiFetchStream: vi.fn(),
}));
vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiFetch,
  apiFetchStream,
}));

import { useResearchStream } from "./useResearchStream";

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

const saved = [
  { id: "m1", role: "user", content: "Build it", metadata_json: null },
  { id: "m2", role: "assistant", content: "Waiting for your approval", metadata_json: null },
];
const runActive = () =>
  Response.json({ detail: "A run is already in progress for this conversation." }, { status: 409 });
const liveStream = () =>
  new Response('event: text_delta\ndata: {"text":"Resumed"}\n\nevent: done\ndata: {}\n\n');

function serve({ live, steered }: { live: boolean; steered: boolean }) {
  apiFetchStream.mockImplementation(async (path: string) => {
    if (path === "/research/stream") return runActive();
    return live ? liveStream() : new Response(null, { status: 404 });
  });
  apiFetch.mockImplementation(async (path: string) => {
    if (path.endsWith("/steer")) {
      if (!steered) throw new Error("No active run");
      return { status: "queued", message_id: "m3", created_at: "" };
    }
    return path.endsWith("/approvals") ? [] : saved;
  });
}

async function send(options: Parameters<ReturnType<typeof useResearchStream>["startResearch"]>[3]) {
  let latest!: ReturnType<typeof useResearchStream>;
  function Harness() {
    latest = useResearchStream();
    return null;
  }
  const root = createRoot(document.createElement("div"));
  await act(async () => root.render(<Harness />));
  await act(async () => {
    await latest.startResearch("approve in the app?", "p1", "c1", options);
  });
  const thread = latest.messages;
  await act(async () => root.unmount());
  return thread;
}

const steers = () => apiFetch.mock.calls.filter(([path]) => path.endsWith("/steer"));

afterEach(() => {
  apiFetch.mockReset();
  apiFetchStream.mockReset();
});

describe("a message sent while the agent is already running", () => {
  it("reaches the live run, which the chat then shows", async () => {
    serve({ live: true, steered: true });
    const queueForLater = vi.fn();
    const text = JSON.stringify(await send({ queueForLater }));

    expect(steers()).toHaveLength(1);
    expect(queueForLater).not.toHaveBeenCalled();
    expect(text).toContain("Waiting for your approval");
    expect(text).toContain("Resumed");
    expect(text).toContain("approve in the app?");
    expect(text).not.toContain('"type":"error"');
  });

  it("is kept for after the run when the run cannot take it", async () => {
    serve({ live: true, steered: false });
    const queueForLater = vi.fn();
    await send({ queueForLater });
    expect(queueForLater).toHaveBeenCalledOnce();
  });

  it("waits with its attachments instead of losing them", async () => {
    serve({ live: true, steered: true });
    const queueForLater = vi.fn();
    await send({ queueForLater, attachmentAssetIds: ["a1"] });
    expect(steers()).toHaveLength(0);
    expect(queueForLater).toHaveBeenCalledOnce();
  });

  it("stays in the chat to retry when there is no run to join", async () => {
    serve({ live: false, steered: false });
    const thread = await send({});
    expect(thread.at(-2)).toMatchObject({ role: "user", unsent: true });
    expect(JSON.stringify(thread.at(-1))).toContain('"type":"error"');
  });
});

it("stops watching a run when its chat leaves the page", async () => {
  let signal: AbortSignal | undefined;
  apiFetch.mockResolvedValue([]);
  apiFetchStream.mockImplementation(async (_path: string, init: RequestInit) => {
    signal = init.signal ?? undefined;
    return new Response(new ReadableStream());
  });
  let latest!: ReturnType<typeof useResearchStream>;
  function Harness() {
    latest = useResearchStream();
    return null;
  }
  const root = createRoot(document.createElement("div"));
  await act(async () => root.render(<Harness />));
  const onAttached = vi.fn();
  await act(async () => void latest.reattachToRun("c1", onAttached));
  expect(onAttached).toHaveBeenCalledOnce();
  expect(signal?.aborted).toBe(false);
  await act(async () => root.unmount());
  expect(signal?.aborted).toBe(true);
});

/** Follows a run whose stream breaks ``drops`` times, each after ``lastsMs``. */
async function followThroughDrops(
  drops: number,
  lastsMs: number,
  seconds = drops * (lastsMs / 1_000 + 2),
  afterwards: () => Response = liveStream,
) {
  vi.useFakeTimers();
  let attaches = 0;
  apiFetch.mockImplementation(async (path: string) => (path.endsWith("/approvals") ? [] : saved));
  apiFetchStream.mockImplementation(async () => {
    attaches += 1;
    if (attaches > drops) return afterwards();
    return new Response(
      new ReadableStream({
        start: (body) =>
          void setTimeout(() => body.error(new TypeError("network error")), lastsMs),
      }),
    );
  });
  let latest!: ReturnType<typeof useResearchStream>;
  function Harness() {
    latest = useResearchStream();
    return null;
  }
  const root = createRoot(document.createElement("div"));
  await act(async () => root.render(<Harness />));
  await act(async () => void latest.reattachToRun("c1"));
  for (let second = 0; second < seconds; second += 1) {
    await act(async () => vi.advanceTimersByTimeAsync(1_000));
  }
  const thread = JSON.stringify(latest.messages);
  await act(async () => root.unmount());
  vi.useRealTimers();
  return thread;
}

describe("a long run on a connection that keeps dropping", () => {
  it("is followed to its end when each reconnect works for a while", async () => {
    const thread = await followThroughDrops(12, 20_000);
    expect(thread).toContain("Resumed");
    expect(thread).not.toContain('"type":"error"');
  });

  it("is still followed when reconnects keep breaking straight away", async () => {
    const thread = await followThroughDrops(12, 0, 200);
    expect(thread).toContain("Resumed");
    expect(thread).not.toContain('"type":"error"');
  });

  it("reports the drop once the server cannot be reached", async () => {
    const thread = await followThroughDrops(1, 0, 90, () => {
      throw new TypeError("Failed to fetch");
    });
    expect(thread).toContain('"type":"error"');
  });
});

describe("a message sent while the agent's branch is merging", () => {
  const held = () =>
    Response.json(
      { detail: "Project branch is not active", code: "branch_not_active" },
      { status: 409 },
    );

  async function sendWhileMerging({ resumes, leaves = false }: { resumes: boolean; leaves?: boolean }) {
    vi.useFakeTimers();
    let tries = 0;
    apiFetch.mockImplementation(async (path: string) => {
      if (path.endsWith("/steer")) throw new Error("held");
      return path.endsWith("/approvals") ? [] : saved;
    });
    apiFetchStream.mockImplementation(async (path: string) => {
      if (path === "/research/stream") {
        tries += 1;
        return tries < 4 ? held() : liveStream();
      }
      return resumes && tries >= 2 ? liveStream() : new Response(null, { status: 404 });
    });
    const queueForLater = vi.fn();
    let latest!: ReturnType<typeof useResearchStream>;
    function Harness() {
      latest = useResearchStream();
      return null;
    }
    const root = createRoot(document.createElement("div"));
    await act(async () => root.render(<Harness />));
    await act(async () => void latest.startResearch("one more file", "p1", "c1", { queueForLater }));
    if (leaves) await act(async () => root.unmount());
    for (let second = 0; second < 12; second += 1) {
      await act(async () => vi.advanceTimersByTimeAsync(1_000));
    }
    const thread = JSON.stringify(latest.messages);
    if (!leaves) await act(async () => root.unmount());
    vi.useRealTimers();
    return { thread, tries, queueForLater };
  }

  it("is sent once the merge is done", async () => {
    const { thread, tries } = await sendWhileMerging({ resumes: false });
    expect(tries).toBe(4);
    expect(thread).toContain("one more file");
    expect(thread).toContain("Resumed");
    expect(thread).not.toContain('"type":"error"');
  });

  it("waits for the agent when it carries on first", async () => {
    const { thread, queueForLater } = await sendWhileMerging({ resumes: true });
    expect(queueForLater).toHaveBeenCalledOnce();
    expect(thread).not.toContain('"type":"error"');
  });

  it("goes back to waiting when the page moves to another branch", async () => {
    const { tries, queueForLater } = await sendWhileMerging({ resumes: false, leaves: true });
    expect(tries).toBe(1);
    expect(queueForLater).toHaveBeenCalledOnce();
  });
});
