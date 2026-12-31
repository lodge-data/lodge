import { describe, expect, it } from "vitest";
import { keepQueuedPrompts, queuedPromptFromText, takeQueuedPrompts } from "./queuedPrompt";

describe("queuedPromptFromText", () => {
  it("sends only the operator's text without appending workspace state", () => {
    const prompt = queuedPromptFromText(
      "which avatars did you recently add?",
      "conversation-1",
    );

    expect(prompt.question).toBe("which avatars did you recently add?");
    expect(prompt.question).not.toContain("Workspace context");
  });
});


it("keeps a chat's waiting messages in order and hands them back once", () => {
  const first = queuedPromptFromText("one more file", "chat-a");
  const second = queuedPromptFromText("and a chart", "chat-a");
  const other = queuedPromptFromText("elsewhere", "chat-b");
  keepQueuedPrompts([first, second, other]);
  keepQueuedPrompts([first]);
  expect(takeQueuedPrompts("chat-a")).toEqual([first, second]);
  expect(takeQueuedPrompts("chat-a")).toEqual([]);
  expect(takeQueuedPrompts("chat-b")).toEqual([other]);
});
