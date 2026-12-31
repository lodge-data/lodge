import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  AGENT_BRANCH_CHECKOUT_EVENT,
  pumpResearchStream,
  type ResearchStreamContext,
} from "@/hooks/researchStreamPump";
import type { ChatMessage, ContentBlock } from "@/hooks/useResearchStream";

beforeEach(() => {
  vi.stubGlobal("window", new EventTarget());
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function stream(data: Record<string, unknown>): ReadableStream<Uint8Array> {
  // The server closes every run's stream with a done event.
  const body = `event: tool_result\ndata: ${JSON.stringify(data)}\n\nevent: done\ndata: {}\n\n`;
  return new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode(body));
      controller.close();
    },
  });
}

function context(): ResearchStreamContext {
  const blocks: ContentBlock[] = [];
  return {
    currentAssistantId: "assistant",
    optimisticUserId: null,
    blocks,
    activeTextBlock: null,
    setMessages: vi.fn() as unknown as ResearchStreamContext["setMessages"],
    setConversationId: vi.fn(),
    setStreamEndReason: vi.fn(),
    deliverSteering: (messages: ChatMessage[]) => messages,
  };
}

describe("agent project-branch checkout", () => {
  it("tells the project shell to check out the exact created branch", async () => {
    const listener = vi.fn();
    window.addEventListener(AGENT_BRANCH_CHECKOUT_EVENT, listener);

    try {
      await pumpResearchStream(
        stream({
          tool: "control_project_branch",
          tool_call_id: "create-branch",
          is_error: false,
          result: {
            ok: true,
            checked_out: true,
            project_id: "project-456",
            conversation_id: "conversation-789",
            branch: { id: "branch-123", name: "feat/clean-ontology" },
          },
        }),
        context(),
      );
    } finally {
      window.removeEventListener(AGENT_BRANCH_CHECKOUT_EVENT, listener);
    }

    expect(listener).toHaveBeenCalledOnce();
    expect((listener.mock.calls[0][0] as CustomEvent).detail).toEqual({
      projectId: "project-456",
      environmentId: "branch-123",
      conversationId: "conversation-789",
    });
  });

  it("follows the agent back to Main", async () => {
    const listener = vi.fn();
    window.addEventListener(AGENT_BRANCH_CHECKOUT_EVENT, listener);

    try {
      await pumpResearchStream(
        stream({
          tool: "execute_shell",
          tool_call_id: "switch-to-main",
          is_error: false,
          result: {
            ok: true,
            checked_out: true,
            project_id: "project-456",
            conversation_id: "conversation-789",
            branch: { id: null, name: "Main", is_main: true },
          },
        }),
        context(),
      );
    } finally {
      window.removeEventListener(AGENT_BRANCH_CHECKOUT_EVENT, listener);
    }

    expect(listener).toHaveBeenCalledOnce();
    expect((listener.mock.calls[0][0] as CustomEvent).detail).toEqual({
      projectId: "project-456",
      environmentId: null,
      conversationId: "conversation-789",
    });
  });

  it("follows a switch whose event arrives in several pieces", async () => {
    const listener = vi.fn();
    window.addEventListener(AGENT_BRANCH_CHECKOUT_EVENT, listener);
    const data = {
      tool: "execute_shell",
      tool_call_id: "large-switch",
      is_error: false,
      result: {
        checked_out: true,
        project_id: "project-456",
        conversation_id: "conversation-789",
        branch: { id: null, name: "Main", is_main: true },
        stdout_preview: "x".repeat(20_000),
      },
    };
    const bytes = new TextEncoder().encode(
      `event: tool_result\ndata: ${JSON.stringify(data)}\n\nevent: done\ndata: {}\n\n`,
    );
    const pieces = new ReadableStream<Uint8Array>({
      start(controller) {
        for (let at = 0; at < bytes.length; at += 4_096) {
          controller.enqueue(bytes.slice(at, at + 4_096));
        }
        controller.close();
      },
    });

    try {
      await pumpResearchStream(pieces, context());
    } finally {
      window.removeEventListener(AGENT_BRANCH_CHECKOUT_EVENT, listener);
    }

    expect(listener).toHaveBeenCalledOnce();
  });

  it("reads every event wherever the stream is cut", async () => {
    const bytes = new TextEncoder().encode(
      'event: text_delta\ndata: {"text":"Hé"}\n\nevent: text_delta\ndata: {"text":"llo"}\n\nevent: done\ndata: {}\n\n',
    );
    for (let cut = 1; cut < bytes.length; cut += 1) {
      const ctx = context();
      await pumpResearchStream(
        new ReadableStream<Uint8Array>({
          start(controller) {
            controller.enqueue(bytes.slice(0, cut));
            controller.enqueue(bytes.slice(cut));
            controller.close();
          },
        }),
        ctx,
      );
      expect(JSON.stringify(ctx.blocks), `cut at ${cut}`).toContain("Héllo");
    }
  });

  it("does not switch branches for ordinary branch inspection", async () => {
    const listener = vi.fn();
    window.addEventListener(AGENT_BRANCH_CHECKOUT_EVENT, listener);

    try {
      await pumpResearchStream(
        stream({
          tool: "control_project_branch",
          tool_call_id: "inspect",
          is_error: false,
          result: {
            ok: true,
            branch: { id: null, name: "Main" },
          },
        }),
        context(),
      );
    } finally {
      window.removeEventListener(AGENT_BRANCH_CHECKOUT_EVENT, listener);
    }

    expect(listener).not.toHaveBeenCalled();
  });

  it("checks out a branch created through the shell SDK", async () => {
    const listener = vi.fn();
    window.addEventListener(AGENT_BRANCH_CHECKOUT_EVENT, listener);

    try {
      await pumpResearchStream(
        stream({
          tool: "execute_shell",
          tool_call_id: "shell-create-branch",
          is_error: false,
          result: {
            ok: true,
            checked_out: true,
            project_id: "project-456",
            conversation_id: "conversation-789",
            branch: { id: "branch-123", name: "feat/shell-runtime" },
          },
        }),
        context(),
      );
    } finally {
      window.removeEventListener(AGENT_BRANCH_CHECKOUT_EVENT, listener);
    }

    expect(listener).toHaveBeenCalledOnce();
    expect((listener.mock.calls[0][0] as CustomEvent).detail).toEqual({
      projectId: "project-456",
      environmentId: "branch-123",
      conversationId: "conversation-789",
    });
  });

  it("follows a switch once, however often the run is replayed", async () => {
    const listener = vi.fn();
    window.addEventListener(AGENT_BRANCH_CHECKOUT_EVENT, listener);
    const checkout = (id: string | null, toolCallId: string) => ({
      tool: "control_project_branch",
      tool_call_id: toolCallId,
      is_error: false,
      result: {
        checked_out: true,
        project_id: "project-456",
        conversation_id: "replayed",
        branch: { id, is_main: id === null },
      },
    });
    for (let replay = 0; replay < 3; replay += 1) {
      await pumpResearchStream(stream(checkout("branch-1", "to-branch")), context());
      await pumpResearchStream(stream(checkout(null, "to-main")), context());
    }
    window.removeEventListener(AGENT_BRANCH_CHECKOUT_EVENT, listener);

    expect(
      listener.mock.calls.map(([event]) => (event as CustomEvent).detail.environmentId),
    ).toEqual(["branch-1", null]);
  });
});
