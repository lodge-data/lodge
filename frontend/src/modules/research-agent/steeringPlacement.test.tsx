import { describe, expect, it } from "vitest";

import type { ChatMessage } from "@/hooks/useResearchStream";

import {
  deliverSteering,
  placeSteeringMessage,
  streamingAssistantIndex,
} from "./steeringPlacement";

/** Where the live transcript puts a steering interjection.
 *
 * It used to be spliced in above the streaming assistant bubble, so a message
 * the operator had just typed appeared above content that was already on
 * screen before they typed it. Both halves are covered here because the
 * placement is only correct if they agree: the message goes last, and the
 * streaming affordance stays on the assistant turn that is still running.
 */

function message(id: string, role: ChatMessage["role"]): ChatMessage {
  return { id, role, blocks: [{ type: "text", text: id }] };
}

function steering(text: string): ChatMessage {
  return {
    id: `steer-${text}`,
    role: "user",
    blocks: [{ type: "text", text }],
    steering: "sent",
  };
}

describe("placeSteeringMessage", () => {
  it("puts the interjection where it was sent, at the bottom", () => {
    const before = [message("question", "user"), message("turn", "assistant")];

    const after = placeSteeringMessage(before, steering("155mm only"));

    expect(after.map((m) => m.id)).toEqual([
      "question",
      "turn",
      "steer-155mm only",
    ]);
  });

  it("keeps successive interjections in the order they were sent", () => {
    let messages = [message("question", "user"), message("turn", "assistant")];
    messages = placeSteeringMessage(messages, steering("first"));
    messages = placeSteeringMessage(messages, steering("second"));

    expect(messages.map((m) => m.id)).toEqual([
      "question",
      "turn",
      "steer-first",
      "steer-second",
    ]);
  });

  it("does not mutate the list it was given", () => {
    const before = [message("turn", "assistant")];

    placeSteeringMessage(before, steering("x"));

    expect(before).toHaveLength(1);
  });
});

describe("streamingAssistantIndex", () => {
  it("stays on the running turn when an interjection sits below it", () => {
    // Keying off `messages.length - 1` would move the streaming indicator onto
    // the operator's own message and strip it from the turn actually running.
    const messages = placeSteeringMessage(
      [message("question", "user"), message("turn", "assistant")],
      steering("155mm only"),
    );

    expect(streamingAssistantIndex(messages)).toBe(1);
    expect(messages[streamingAssistantIndex(messages)].id).toBe("turn");
  });

  it("picks the latest assistant turn across several exchanges", () => {
    const messages = [
      message("q1", "user"),
      message("turn-1", "assistant"),
      message("q2", "user"),
      message("turn-2", "assistant"),
    ];

    expect(streamingAssistantIndex(messages)).toBe(3);
  });

  it("reports none when nothing has been answered yet", () => {
    expect(streamingAssistantIndex([message("question", "user")])).toBe(-1);
    expect(streamingAssistantIndex([])).toBe(-1);
  });
});

describe("deliverSteering", () => {
  it("opens a fresh assistant bubble below the interjection", () => {
    // The bug this fixes: the interjection was appended, but the bubble it
    // was aimed at kept growing above it, so it slid to the bottom of a turn
    // that carried on without it.
    const messages = placeSteeringMessage(
      [message("question", "user"), message("turn-before", "assistant")],
      steering("155mm only"),
    );

    const after = deliverSteering(messages, {
      text: "155mm only",
      assistantId: "turn-after",
    });

    expect(after.map((m) => m.id)).toEqual([
      "question",
      "turn-before",
      "steer-155mm only",
      "turn-after",
    ]);
    // Everything the agent says next lands in the new bubble, below the steer.
    expect(streamingAssistantIndex(after)).toBe(3);
  });

  it("settles the pending interjection rather than duplicating it", () => {
    const messages = placeSteeringMessage(
      [message("turn", "assistant")],
      steering("focus"),
    );

    const after = deliverSteering(messages, {
      text: "focus",
      assistantId: "next",
    });

    const steers = after.filter((m) => m.steering);
    expect(steers).toHaveLength(1);
    expect(steers[0].steering).toBe("delivered");
  });

  it("seeds an interjection when none is on screen", () => {
    // Attaching to a run steered from another tab: there is no optimistic
    // bubble to settle, but the operator still has to see what was sent.
    const after = deliverSteering([message("turn", "assistant")], {
      text: "sent from elsewhere",
      assistantId: "next",
    });

    expect(after.map((m) => m.role)).toEqual(["assistant", "user", "assistant"]);
    expect(after[1].blocks).toEqual([
      { type: "text", text: "sent from elsewhere" },
    ]);
    expect(after[1].steering).toBe("delivered");
  });

  it("keeps successive steers each above the output they produced", () => {
    let messages: ChatMessage[] = [message("turn-1", "assistant")];
    messages = placeSteeringMessage(messages, steering("first"));
    messages = deliverSteering(messages, { text: "first", assistantId: "turn-2" });
    messages = placeSteeringMessage(messages, steering("second"));
    messages = deliverSteering(messages, { text: "second", assistantId: "turn-3" });

    expect(messages.map((m) => m.id)).toEqual([
      "turn-1",
      "steer-first",
      "turn-2",
      "steer-second",
      "turn-3",
    ]);
  });
});

it("shows an interjection once when a reload rejoins the turn that took it in", () => {
  const text = "Use ESPN";
  const saved = (id: string): ChatMessage => ({
    id,
    role: "user",
    blocks: [{ type: "text", text }],
    steering: "delivered",
  });
  const loaded: ChatMessage[] = [saved("row-1"), saved("row-2"), { id: "live", role: "assistant", blocks: [] }];
  const once = deliverSteering(loaded, { text, assistantId: "a" });
  expect(once.map((message) => message.id)).toEqual(["row-1", "live", "a-steer", "a"]);
  // Sent twice, so it shows twice, each where it landed.
  const twice = deliverSteering(once, { text, assistantId: "b" });
  expect(twice.map((message) => message.id)).toEqual(["live", "a-steer", "a", "b-steer", "b"]);
});
