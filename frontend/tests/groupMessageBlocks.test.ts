import { describe, expect, it } from "vitest";

import { groupMessageBlocks } from "../src/modules/research-agent/groupMessageBlocks";
import type { ContentBlock } from "../src/hooks/useResearchStream";

describe("groupMessageBlocks", () => {
  it("keeps pending tool starts in the work group for activity rendering", () => {
    const blocks: ContentBlock[] = [
      toolStart("call-1", "web_search", { query: "market size" }),
      toolStart("call-2", "web_search", { query: "competitors" }),
    ];

    const result = groupMessageBlocks(blocks);

    expect(result.groups).toHaveLength(1);
    expect(result.groups[0]).toMatchObject({
      kind: "work",
      toolCallCount: 0,
    });
    expect(result.groups[0].blocks.map(({ block }) => block.type)).toEqual([
      "tool_start",
      "tool_start",
    ]);
    expect(result.toolInputByCallId.get("call-1")).toEqual({
      query: "market size",
    });
    expect(result.toolInputByCallId.get("call-2")).toEqual({
      query: "competitors",
    });
    expect(result.hasPendingToolStart).toBe(true);
  });

  it("keeps adjacent thinking visible outside the pending tool work group", () => {
    const blocks: ContentBlock[] = [
      { type: "thinking", text: "Checking the sources." },
      { type: "thinking", text: "Still checking." },
      toolStart("call-1", "web_search", { query: "market size" }),
    ];

    const result = groupMessageBlocks(blocks);

    expect(result.groups).toHaveLength(2);
    expect(result.groups[0]).toMatchObject({
      kind: "prose",
      toolCallCount: 0,
    });
    expect(result.groups[0].blocks.map(({ block }) => block.type)).toEqual([
      "thinking",
      "thinking",
    ]);
    expect(result.groups[1]).toMatchObject({
      kind: "work",
      toolCallCount: 0,
    });
    expect(result.groups[1].blocks.map(({ block }) => block.type)).toEqual([
      "tool_start",
    ]);
    expect(result.hasPendingToolStart).toBe(true);
  });

  it("uses tool starts as activity entries and input metadata once the result arrives", () => {
    const blocks: ContentBlock[] = [
      toolStart("call-1", "web_search", { query: "market size" }),
      toolResult("call-1", "web_search", { results: [{ title: "Example" }] }),
    ];

    const result = groupMessageBlocks(blocks);

    expect(result.groups).toHaveLength(1);
    expect(result.groups[0].toolCallCount).toBe(1);
    expect(result.groups[0].blocks.map(({ block }) => block.type)).toEqual([
      "tool_start",
      "tool_result",
    ]);
    expect(result.toolInputByCallId.get("call-1")).toEqual({
      query: "market size",
    });
    expect(result.hasPendingToolStart).toBe(false);
  });

  it("keeps interstitial text and thinking outside tool work groups", () => {
    const blocks: ContentBlock[] = [
      toolResult("call-1", "edit_cell", {}),
      { type: "text", text: "Now let me run it." },
      { type: "thinking", text: "should be quick" },
      toolResult("call-2", "run_cell", {}),
      { type: "text", text: "Now let me check the output." },
      toolResult("call-3", "list_cells", {}),
    ];

    const result = groupMessageBlocks(blocks);

    expect(result.groups.map((group) => group.kind)).toEqual([
      "work",
      "prose",
      "work",
      "prose",
      "work",
    ]);
    expect(result.groups[0].toolCallCount).toBe(1);
    expect(result.groups[2].toolCallCount).toBe(1);
    expect(result.groups[4].toolCallCount).toBe(1);
    expect(
      result.groups
        .flatMap((group) => group.blocks)
        .filter(({ block }) => block.type === "tool_result")
        .map(({ block }) => (block as { tool: string }).tool),
    ).toEqual(["edit_cell", "run_cell", "list_cells"]);
    expect(result.groups.flatMap((group) => group.blocks.map(({ block }) => block.type))).toEqual([
      "tool_result",
      "text",
      "thinking",
      "tool_result",
      "text",
      "tool_result",
    ]);
  });

  it("keeps leading prose and trailing answer text outside the work span", () => {
    const blocks: ContentBlock[] = [
      { type: "text", text: "Here is what I will do." },
      toolResult("call-1", "edit_cell", {}),
      toolResult("call-2", "run_cell", {}),
      { type: "text", text: "## Findings\n\nDone." },
    ];

    const result = groupMessageBlocks(blocks);

    expect(result.groups.map((g) => g.kind)).toEqual([
      "prose",
      "work",
      "prose",
    ]);
    expect(result.groups[0].blocks).toHaveLength(1);
    expect(result.groups[1].toolCallCount).toBe(2);
    expect(result.groups[2].blocks).toHaveLength(1);
    const trailing = result.groups[2].blocks[0].block;
    expect(
      trailing.type === "text" && trailing.text.startsWith("## Findings"),
    ).toBe(true);
  });

  it("keeps empty interstitial text outside the work spans", () => {
    const blocks: ContentBlock[] = [
      toolResult("call-1", "edit_cell", {}),
      { type: "text", text: "   " },
      toolResult("call-2", "run_cell", {}),
    ];

    const result = groupMessageBlocks(blocks);

    expect(result.groups).toHaveLength(3);
    expect(result.groups[0].blocks.map(({ block }) => block.type)).toEqual([
      "tool_result",
    ]);
    expect(result.groups[1].blocks.map(({ block }) => block.type)).toEqual([
      "text",
    ]);
    expect(result.groups[2].blocks.map(({ block }) => block.type)).toEqual([
      "tool_result",
    ]);
  });

  it("treats messages with only prose as a single prose group", () => {
    const blocks: ContentBlock[] = [
      { type: "text", text: "Hello." },
      { type: "thinking", text: "considering" },
      { type: "text", text: "Goodbye." },
    ];

    const result = groupMessageBlocks(blocks);

    expect(result.groups).toHaveLength(1);
    expect(result.groups[0].kind).toBe("prose");
    expect(result.groups[0].toolCallCount).toBe(0);
  });

  it("during streaming, pending starts do not pull text into the work group", () => {
    const blocks: ContentBlock[] = [
      { type: "thinking", text: "looking up the docs" },
      toolStart("call-1", "web_search", { query: "vite" }),
    ];

    const result = groupMessageBlocks(blocks);

    expect(result.hasPendingToolStart).toBe(true);
    expect(result.groups).toHaveLength(2);
    expect(result.groups[0].kind).toBe("prose");
    expect(result.groups[0].blocks.map(({ block }) => block.type)).toEqual([
      "thinking",
    ]);
    expect(result.groups[1].kind).toBe("work");
    expect(result.groups[1].blocks.map(({ block }) => block.type)).toEqual([
      "tool_start",
    ]);
  });
});

function toolStart(
  toolCallId: string,
  tool: string,
  input: Record<string, unknown>,
): ContentBlock {
  return { type: "tool_start", tool, input, toolCallId };
}

function toolResult(
  toolCallId: string,
  tool: string,
  result: Record<string, unknown>,
): ContentBlock {
  return {
    type: "tool_result",
    tool,
    result,
    toolCallId,
    isError: false,
  };
}
