import { describe, expect, it } from "vitest";

import type { ContentBlock } from "@/hooks/useResearchStream";
import {
  appendStreamTextDelta,
  reconcileStreamTextFinal,
  type ActiveTextBlock,
} from "./streamTextModel";

describe("appendStreamTextDelta", () => {
  it("creates a new text block on the first delta and accumulates subsequent deltas into it", () => {
    const blocks: ContentBlock[] = [];

    let active = appendStreamTextDelta(blocks, null, "Done: part one. ");
    active = appendStreamTextDelta(blocks, active, "Part two ");
    active = appendStreamTextDelta(blocks, active, "and part three.");

    expect(blocks).toEqual([
      { type: "text", text: "Done: part one. Part two and part three." },
    ]);
    expect(active).toBe(blocks[0]);
  });

  it("ignores empty deltas without creating a block", () => {
    const blocks: ContentBlock[] = [];

    const active = appendStreamTextDelta(blocks, null, "");

    expect(blocks).toEqual([]);
    expect(active).toBeNull();
  });

  it("starts a fresh block after a tool event closed the previous segment", () => {
    const blocks: ContentBlock[] = [];
    appendStreamTextDelta(blocks, null, "Checking the workspace now.");
    blocks.push({
      type: "tool_start",
      tool: "query_project_sql",
      input: {},
      toolCallId: "call-1",
    });

    // tool_start resets the active block to null in the stream handler.
    const active = appendStreamTextDelta(blocks, null, "Done: found 3 tables.");

    expect(blocks).toHaveLength(3);
    expect(blocks[0]).toEqual({
      type: "text",
      text: "Checking the workspace now.",
    });
    expect(blocks[2]).toEqual({ type: "text", text: "Done: found 3 tables." });
    expect(active).toBe(blocks[2]);
  });
});

describe("reconcileStreamTextFinal", () => {
  it("replaces the delta-accumulated block with the validated final text", () => {
    const blocks: ContentBlock[] = [];
    const active = appendStreamTextDelta(
      blocks,
      null,
      "1695c6d`)\n- **Name:** Pipeline",
    );

    reconcileStreamTextFinal(
      blocks,
      active,
      "The pipeline is ready and has a connector-completion trigger.",
    );

    expect(blocks).toEqual([
      {
        type: "text",
        text: "The pipeline is ready and has a connector-completion trigger.",
      },
    ]);
  });

  it("keeps narration blocks closed by tool events and only replaces the active segment", () => {
    const blocks: ContentBlock[] = [];
    appendStreamTextDelta(blocks, null, "Checking the workspace now.");
    blocks.push({
      type: "tool_result",
      tool: "query_project_sql",
      result: {},
      toolCallId: "call-1",
      isError: false,
    });
    const active = appendStreamTextDelta(blocks, null, "Done: draft answer");

    reconcileStreamTextFinal(blocks, active, "Done: the final answer.");

    expect(blocks[0]).toEqual({
      type: "text",
      text: "Checking the workspace now.",
    });
    expect(blocks[2]).toEqual({ type: "text", text: "Done: the final answer." });
  });

  it("removes the active block when the final is empty (stale deltas from a discarded attempt)", () => {
    const blocks: ContentBlock[] = [];
    const active = appendStreamTextDelta(
      blocks,
      null,
      "Done: I coded a batch and can continue.",
    );

    reconcileStreamTextFinal(blocks, active, "");

    expect(blocks).toEqual([]);
  });

  it("appends a fresh block when no deltas streamed for the segment", () => {
    const blocks: ContentBlock[] = [
      {
        type: "tool_result",
        tool: "query_project_sql",
        result: {},
        toolCallId: "call-1",
        isError: true,
      },
    ];

    reconcileStreamTextFinal(
      blocks,
      null,
      "I stopped after three consecutive table-SQL errors.",
    );

    expect(blocks).toHaveLength(2);
    expect(blocks[1]).toEqual({
      type: "text",
      text: "I stopped after three consecutive table-SQL errors.",
    });
  });

  it("does nothing when there is no active block and the final is empty", () => {
    const blocks: ContentBlock[] = [];

    reconcileStreamTextFinal(blocks, null, "");

    expect(blocks).toEqual([]);
  });

  it("preserves identity-based replacement when other blocks were appended after the active block", () => {
    const blocks: ContentBlock[] = [];
    const active: ActiveTextBlock | null = appendStreamTextDelta(
      blocks,
      null,
      "partial",
    );
    blocks.push({
      type: "tool_start",
      tool: "update_plan",
      input: {},
      toolCallId: "call-2",
    });

    // The handler nulls the active block on tool_start, but guard the
    // model function itself: replacing targets the exact block instance.
    reconcileStreamTextFinal(blocks, active, "full text");

    expect(blocks[0]).toEqual({ type: "text", text: "full text" });
    expect(blocks[1]).toMatchObject({ type: "tool_start" });
  });
});
