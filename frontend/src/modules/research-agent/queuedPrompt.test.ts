import { describe, expect, it } from "vitest";
import { queuedPromptFromText } from "./queuedPrompt";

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
