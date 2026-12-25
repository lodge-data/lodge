import { describe, expect, it, vi } from "vitest";

import { pumpResearchStream } from "@/hooks/researchStreamPump";
import type { ResearchStreamContext } from "@/hooks/researchStreamPump";
import type { ChatMessage, ContentBlock } from "@/hooks/useResearchStream";

/**
 * Approval prompts arriving over SSE.
 *
 * The behaviour worth pinning is that a settled prompt stays in the
 * transcript with its answer attached: that pairing is the audit trail
 * for the write the agent made next.
 */

function sse(events: [string, unknown][]): ReadableStream<Uint8Array> {
  const text = events
    .map(([type, data]) => `event: ${type}\ndata: ${JSON.stringify(data)}\n\n`)
    .join("");
  // The server closes every run's stream with a done event.
  const closed = `${text}event: done\ndata: {}\n\n`;
  return new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode(closed));
      controller.close();
    },
  });
}

function context(): { ctx: ResearchStreamContext; blocks: ContentBlock[] } {
  const blocks: ContentBlock[] = [];
  const ctx = {
    currentAssistantId: "a1",
    optimisticUserId: null,
    blocks,
    activeTextBlock: null,
    setMessages: vi.fn() as unknown as ResearchStreamContext["setMessages"],
    setConversationId: vi.fn(),
    setStreamEndReason: vi.fn(),
    deliverSteering: (m: ChatMessage[]) => m,
  } satisfies ResearchStreamContext;
  return { ctx, blocks };
}

const REQUEST = {
  request_id: "req-1",
  tool: "exec_project_sql",
  subject: "datatable:rowing_2024",
  reason: "Create DataTable 'rowing_2024' from a SQL query",
  preview: {
    summary: "Create DataTable 'rowing_2024' from a SQL query",
    subject: "datatable:rowing_2024",
    details: [
      { label: "new table", value: "rowing_2024" },
      { label: "statement", value: "SELECT a, b FROM rosters" },
    ],
    reversible: true,
  },
};

describe("approval prompts over SSE", () => {
  it("renders the concrete change, not just the tool name", async () => {
    const { ctx, blocks } = context();
    await pumpResearchStream(sse([["approval_request", REQUEST]]), ctx);

    expect(blocks).toHaveLength(1);
    const block = blocks[0];
    expect(block.type).toBe("approval");
    if (block.type !== "approval") throw new Error("expected approval block");
    expect(block.summary).toBe("Create DataTable 'rowing_2024' from a SQL query");
    expect(block.details).toContainEqual({
      label: "statement",
      value: "SELECT a, b FROM rosters",
    });
    // Still live: no decision yet.
    expect(block.decision).toBeNull();
  });

  it("settles the card in place rather than dropping it", async () => {
    const { ctx, blocks } = context();
    await pumpResearchStream(
      sse([
        ["approval_request", REQUEST],
        ["approval_resolved", { request_id: "req-1", decision: "approve_once" }],
      ]),
      ctx,
    );

    expect(blocks).toHaveLength(1);
    const block = blocks[0];
    if (block.type !== "approval") throw new Error("expected approval block");
    expect(block.decision).toBe("approve_once");
    // The prompt text survives so the transcript records what was approved.
    expect(block.details).toHaveLength(2);
  });

  it("does not duplicate a pending card replayed after reconnect", async () => {
    const { ctx, blocks } = context();
    await pumpResearchStream(sse([["approval_request", REQUEST]]), ctx);
    await pumpResearchStream(sse([["approval_request", REQUEST]]), ctx);

    expect(blocks).toHaveLength(1);
    expect(blocks[0]).toMatchObject({
      type: "approval",
      requestId: "req-1",
    });
  });

  it("records a timeout distinctly from a refusal", async () => {
    const { ctx, blocks } = context();
    await pumpResearchStream(
      sse([
        ["approval_request", REQUEST],
        ["approval_resolved", { request_id: "req-1", decision: "timeout" }],
      ]),
      ctx,
    );
    const block = blocks[0];
    if (block.type !== "approval") throw new Error("expected approval block");
    expect(block.decision).toBe("timeout");
  });

  it("ignores a resolution for an unknown request", async () => {
    const { ctx, blocks } = context();
    await pumpResearchStream(
      sse([
        ["approval_request", REQUEST],
        ["approval_resolved", { request_id: "other", decision: "deny" }],
      ]),
      ctx,
    );
    const block = blocks[0];
    if (block.type !== "approval") throw new Error("expected approval block");
    expect(block.decision).toBeNull();
  });

  it("marks an irreversible change so the card can warn", async () => {
    const { ctx, blocks } = context();
    await pumpResearchStream(
      sse([
        [
          "approval_request",
          { ...REQUEST, preview: { ...REQUEST.preview, reversible: false } },
        ],
      ]),
      ctx,
    );
    const block = blocks[0];
    if (block.type !== "approval") throw new Error("expected approval block");
    expect(block.reversible).toBe(false);
  });

  it("shows details and irreversible warnings for nested tool approvals", async () => {
    const { ctx, blocks } = context();
    await pumpResearchStream(
      sse([["approval_request", {
        request_id: "nested-1",
        tool: "control_ontology_workspace",
        reason: "Retire a mapping",
        subject: "mapping:jobs",
        details: [{ label: "mapping", value: "Jobs" }],
        reversible: false,
      }]]),
      ctx,
    );

    expect(blocks[0]).toMatchObject({
      type: "approval",
      summary: "Retire a mapping",
      subject: "mapping:jobs",
      details: [{ label: "mapping", value: "Jobs" }],
      reversible: false,
    });
  });

  it("survives a prompt with no preview payload", async () => {
    // Defensive: the reason field is the fallback so a schema drift
    // upstream degrades to a plainer prompt rather than a blank card the
    // operator cannot act on.
    const { ctx, blocks } = context();
    await pumpResearchStream(
      sse([
        [
          "approval_request",
          { request_id: "req-2", tool: "t", reason: "Do the thing" },
        ],
      ]),
      ctx,
    );
    const block = blocks[0];
    if (block.type !== "approval") throw new Error("expected approval block");
    expect(block.summary).toBe("Do the thing");
    expect(block.details).toEqual([]);
  });
});

it("keeps a complete multiline patch in a nested approval", async () => {
  const { ctx, blocks } = context();
  const patch = `*** Begin Patch\n${"  context\n".repeat(300)}*** End Patch\n`;
  await pumpResearchStream(sse([["approval_request", {
    request_id: "long-patch", tool: "control_app_workspace", subject: "app",
    reason: "Update app", details: [{ label: "patch", value: patch }], reversible: true,
  }]]), ctx);
  const block = blocks[0];
  if (block.type !== "approval") throw new Error("expected approval block");
  expect(block.details).toEqual([{ label: "patch", value: patch }]);
});
