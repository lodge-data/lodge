import { describe, expect, it } from "vitest";

import { handedPrompt, handedPromptOf } from "./handedPrompt";

describe("handed prompt", () => {
  it("round-trips through history state", () => {
    expect(handedPromptOf(handedPrompt("Track orders"))).toBe("Track orders");
  });

  it("reads nothing from state a link could not have set", () => {
    expect(handedPromptOf(null)).toBeNull();
    expect(handedPromptOf(undefined)).toBeNull();
    expect(handedPromptOf("Track orders")).toBeNull();
    expect(handedPromptOf({ sendPrompt: 42 })).toBeNull();
    expect(handedPromptOf({ other: "Track orders" })).toBeNull();
  });
});
