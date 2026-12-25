import { describe, expect, it, vi } from "vitest";

import { interruptedTurnMessage } from "@/modules/research-agent/streamErrorModel";
import {
  pumpResearchStream,
  StreamClosedEarlyError,
  type ResearchStreamContext,
} from "./researchStreamPump";

function continuationStream(doneData: Record<string, boolean>): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controller) {
      controller.enqueue(
        new TextEncoder().encode(
          `event: done\ndata: ${JSON.stringify(doneData)}\n\n`,
        ),
      );
      controller.close();
    },
  });
}

describe.each([
  ["checkpoint", { checkpointed: true }],
  ["active goal turn", { goal_continues: true }],
])("%s stream event", (_label, doneData) => {
  it("marks the stream for automatic continuation instead of completion", async () => {
    const setStreamEndReason = vi.fn();
    const context: ResearchStreamContext = {
      currentAssistantId: "assistant",
      optimisticUserId: null,
      blocks: [],
      activeTextBlock: null,
      setMessages: vi.fn() as unknown as ResearchStreamContext["setMessages"],
      setConversationId: vi.fn(),
      setStreamEndReason,
      deliverSteering: (messages) => messages,
    };

    await pumpResearchStream(continuationStream(doneData), context);

    expect(context.continuationPending).toBe(true);
    expect(setStreamEndReason).toHaveBeenCalledWith("continuing");
  });
});

function sseStream(chunks: string[]): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(new TextEncoder().encode(chunk));
      controller.close();
    },
  });
}

function bareContext(): ResearchStreamContext {
  return {
    currentAssistantId: "assistant",
    optimisticUserId: null,
    blocks: [],
    activeTextBlock: null,
    setMessages: vi.fn() as unknown as ResearchStreamContext["setMessages"],
    setConversationId: vi.fn(),
    setStreamEndReason: vi.fn(),
    deliverSteering: (messages) => messages,
  };
}

describe("stream end", () => {
  it("treats a stream that closes before its done event as a dropped connection", async () => {
    const stream = sseStream([`event: conversation\ndata: {"conversation_id":"c1"}\n\n`]);

    await expect(pumpResearchStream(stream, bareContext())).rejects.toBeInstanceOf(
      StreamClosedEarlyError,
    );
  });

  it("finishes quietly once the done event arrives", async () => {
    const context = bareContext();
    await pumpResearchStream(sseStream([`event: done\ndata: {}\n\n`]), context);
    expect(context.finished).toBe(true);
  });
});

describe("a run cut off mid-turn", () => {
  it("reads the same live as after a reload", async () => {
    const context = bareContext();
    const cutOff = JSON.stringify({ message: "stopped reporting progress", code: "run_interrupted" });
    await pumpResearchStream(
      sseStream([`event: error\ndata: ${cutOff}\n\nevent: done\ndata: {}\n\n`]),
      context,
    );
    expect(context.blocks).toEqual([
      expect.objectContaining({ type: "error", kind: "interrupted", message: interruptedTurnMessage() }),
    ]);
  });
});
