// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ChatMessage } from "@/hooks/useResearchStream";
import { useResearchMessageReplay } from "./useResearchMessageReplay";

const api = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => ({ apiFetch: api.apiFetch }));

const question: ChatMessage = {
  id: "client-question",
  role: "user",
  blocks: [{ type: "text", text: "Which suppliers are late?" }],
};

function settledThread(unsent: boolean): ChatMessage[] {
  return [
    { ...question, unsent },
    {
      id: "client-answer",
      role: "assistant",
      blocks: [
        { type: "error", kind: "rate_limit", message: "Busy", detail: null, autoRetry: false },
      ],
    },
  ];
}

let handle: ReturnType<typeof useResearchMessageReplay> | null = null;

function Harness(props: Parameters<typeof useResearchMessageReplay>[0]) {
  handle = useResearchMessageReplay(props);
  return null;
}

async function retryAnswer(thread: ChatMessage[], conversationId: string | null) {
  const startResearch = vi.fn();
  const setMessages = vi.fn();
  const container = document.createElement("div");
  const root = createRoot(container);
  await act(async () => {
    root.render(
      <Harness
        messages={thread}
        conversationId={conversationId}
        projectId="project-1"
        isStreaming={false}
        setMessages={setMessages}
        startResearch={startResearch}
        setComposerInput={vi.fn()}
        queuePrompt={vi.fn()}
      />,
    );
  });
  await act(async () => {
    await handle?.handleRetryMessage("client-answer");
  });
  root.unmount();
  return startResearch;
}

describe("useResearchMessageReplay", () => {
  afterEach(() => {
    api.apiFetch.mockReset();
  });

  it("resends an unsent question without rewinding the stored conversation", async () => {
    const startResearch = await retryAnswer(settledThread(true), "conversation-1");

    expect(api.apiFetch).not.toHaveBeenCalled();
    expect(startResearch).toHaveBeenCalledWith(
      "Which suppliers are late?",
      "project-1",
      "conversation-1",
      { displayText: "Which suppliers are late?", queueForLater: expect.any(Function) },
    );
  });

  it("resends an unsent first question of a chat that does not exist yet", async () => {
    const startResearch = await retryAnswer(settledThread(true), null);

    expect(api.apiFetch).not.toHaveBeenCalled();
    expect(startResearch).toHaveBeenCalledWith(
      "Which suppliers are late?",
      "project-1",
      undefined,
      { displayText: "Which suppliers are late?", queueForLater: expect.any(Function) },
    );
  });

  it("resumes a saved turn's checkpoint as before", async () => {
    const startResearch = await retryAnswer(settledThread(false), "conversation-1");

    expect(startResearch).toHaveBeenCalledWith("", "project-1", "conversation-1", {
      suppressUserMessage: true,
      resumeCheckpoint: true,
    });
  });
});
