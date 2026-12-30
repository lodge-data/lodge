import { afterEach, beforeEach, expect, it, vi } from "vitest";

import {
  pumpResearchStream,
  SILENT_STREAM_MS,
  StreamClosedEarlyError,
  type ResearchStreamContext,
} from "./researchStreamPump";

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

function open() {
  let feed!: ReadableStreamDefaultController<Uint8Array>;
  const cancelled = vi.fn();
  const body = new ReadableStream<Uint8Array>({
    start: (controller) => void (feed = controller),
    cancel: cancelled,
  });
  const ctx: ResearchStreamContext = {
    currentAssistantId: "a",
    optimisticUserId: null,
    blocks: [],
    activeTextBlock: null,
    setMessages: vi.fn(),
    setConversationId: vi.fn(),
    setStreamEndReason: vi.fn(),
    deliverSteering: (messages) => messages,
  };
  const write = (text: string) => feed.enqueue(new TextEncoder().encode(text));
  return { run: pumpResearchStream(body, ctx), write, cancelled };
}

it("gives up on a stream that has gone silent, so the page can rejoin the run", async () => {
  const { run, cancelled } = open();
  const ended = expect(run).rejects.toBeInstanceOf(StreamClosedEarlyError);
  await vi.advanceTimersByTimeAsync(SILENT_STREAM_MS);
  await ended;
  expect(cancelled).toHaveBeenCalled();
});

it("stays with a quiet run that still sends its sign of life", async () => {
  const { run, write } = open();
  const settled = vi.fn();
  run.catch(settled);
  for (let i = 0; i < 4; i += 1) {
    await vi.advanceTimersByTimeAsync(SILENT_STREAM_MS - 1_000);
    write(": keepalive\n\n");
  }
  await vi.advanceTimersByTimeAsync(1_000);
  expect(settled).not.toHaveBeenCalled();
});
