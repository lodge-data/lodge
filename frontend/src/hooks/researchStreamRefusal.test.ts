import { describe, expect, it } from "vitest";

import { settleRefusedTurn } from "./researchStreamRefusal";
import type { ChatMessage } from "./useResearchStream";

const earlier: ChatMessage = {
  id: "saved-answer",
  role: "assistant",
  blocks: [{ type: "text", text: "Earlier answer" }],
};
const question: ChatMessage = {
  id: "client-question",
  role: "user",
  blocks: [{ type: "text", text: "Which suppliers are late?" }],
};
const pendingAnswer: ChatMessage = { id: "client-answer", role: "assistant", blocks: [] };
const thread = [earlier, question, pendingAnswer];
const turn = { userId: question.id, assistantId: pendingAnswer.id };

describe("settleRefusedTurn", () => {
  it("keeps the question and answers it with the AI settings card when no AI is connected", () => {
    const settled = settleRefusedTurn(thread, turn, {
      kind: "ai_not_configured",
      message: "Connect your own AI model provider in AI settings to use this feature.",
      detail: null,
    });

    expect(settled.map((message) => message.id)).toEqual([
      "saved-answer",
      "client-question",
      "client-answer",
    ]);
    expect(settled[1]).toMatchObject({ unsent: true, blocks: question.blocks });
    expect(settled[2].blocks).toEqual([
      {
        type: "error",
        kind: "ai_not_configured",
        message: "Connect your own AI model provider in AI settings to use this feature.",
        detail: null,
        autoRetry: false,
      },
    ]);
    expect(settled[0]).toBe(earlier);
  });

  it("keeps the question for any other refusal too, with a retryable card", () => {
    const settled = settleRefusedTurn(thread, turn, {
      kind: "rate_limit",
      message: "You already have several agent runs in progress.",
      detail: "Stream failed: 429",
    });

    expect(settled[1]).toMatchObject({ unsent: true });
    expect(settled[2].blocks).toEqual([
      {
        type: "error",
        kind: "rate_limit",
        message: "You already have several agent runs in progress.",
        detail: "Stream failed: 429",
        autoRetry: false,
      },
    ]);
  });
});
