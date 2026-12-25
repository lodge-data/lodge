import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { ChatMessage } from "@/hooks/useResearchStream";
import { MessageBubble } from "@/modules/research-agent/ChatMessageBubble";

function userMessage(text: string): ChatMessage {
  return {
    id: "message-1",
    role: "user",
    blocks: [{ type: "text", text }],
  };
}

describe("MessageBubble", () => {
  it("wraps long pasted user prompts horizontally without height-clamping them", () => {
    const longPrompt = Array.from(
      { length: 30 },
      (_, index) => `Paragraph ${index + 1}: ${"outreach copy ".repeat(12)}`,
    ).join("\n\n") + "\n\nhttps://example.com/" + "very-long-url-token-".repeat(40);

    const html = renderToStaticMarkup(
      <MessageBubble
        message={userMessage(longPrompt)}
        projectId="project-1"
        canAct={false}
        isStreamingThis={false}
      />,
    );

    expect(html).toContain("overflow-wrap:anywhere");
    expect(html).not.toContain("max-h-72");
    expect(html).not.toContain("Show full message");
  });

  it("shimmers only the latest thinking preview while the response streams", () => {
    const message: ChatMessage = {
      id: "assistant-1",
      role: "assistant",
      blocks: [
        { type: "thinking", text: "First I will inspect the source." },
        { type: "thinking", text: "Now I am checking the current schema." },
      ],
    };

    const html = renderToStaticMarkup(
      <MessageBubble
        message={message}
        projectId="project-1"
        canAct={false}
        isStreamingThis
      />,
    );

    expect(html).toContain("First I will inspect the source.");
    expect(html).toContain("Now I am checking the current schema.");
    expect(html).toContain("Working for 0s");
    expect(html).toContain('aria-expanded="false"');
    expect(html.match(/lodge-thinking-shimmer/g)).toHaveLength(1);
    expect(html).toContain('data-thinking-active="true"');
  });

  it("renders the empty streaming state as a compact timed shimmer", () => {
    const html = renderToStaticMarkup(
      <MessageBubble
        message={{ id: "assistant-empty", role: "assistant", blocks: [] }}
        projectId="project-1"
        canAct={false}
        isStreamingThis
      />,
    );

    expect(html).toContain("Working for 0s");
    expect(html).toContain("lodge-thinking-shimmer");
    expect(html).toContain("Thinking");
    expect(html).not.toContain("Thinking...");
  });

  it("renders completed thinking without animation", () => {
    const message: ChatMessage = {
      id: "assistant-2",
      role: "assistant",
      blocks: [{ type: "thinking", text: "I checked the schema." }],
    };

    const html = renderToStaticMarkup(
      <MessageBubble
        message={message}
        projectId="project-1"
        canAct={false}
        isStreamingThis={false}
      />,
    );

    expect(html).toContain("I checked the schema.");
    expect(html).not.toContain("lodge-thinking-shimmer");
    expect(html).not.toContain("data-thinking-active");
  });

  it("stops shimmering reasoning once the agent moves to a tool", () => {
    const message: ChatMessage = {
      id: "assistant-3",
      role: "assistant",
      blocks: [
        { type: "thinking", text: "I will inspect the ontology." },
        {
          type: "tool_start",
          tool: "query_ontology",
          input: {},
          toolCallId: "call-1",
        },
      ],
    };

    const html = renderToStaticMarkup(
      <MessageBubble
        message={message}
        projectId="project-1"
        canAct={false}
        isStreamingThis
      />,
    );

    expect(html).toContain("I will inspect the ontology.");
    expect(html).not.toContain("lodge-thinking-shimmer");
  });
});
