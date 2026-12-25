import { describe, expect, it } from "vitest";

import type { ContentBlock } from "@/hooks/useResearchStream";

import { groupMessageBlocks } from "./groupMessageBlocks";

const toolStart = (id: string, tool = "list_documents"): ContentBlock => ({
  type: "tool_start",
  tool,
  input: {},
  toolCallId: id,
});

const toolResult = (id: string, tool = "list_documents"): ContentBlock => ({
  type: "tool_result",
  tool,
  result: {},
  toolCallId: id,
  isError: false,
});

const text = (value: string): ContentBlock => ({ type: "text", text: value });

/** Find which group kind a given block index landed in. */
function kindOfIndex(
  groups: ReturnType<typeof groupMessageBlocks>["groups"],
  index: number,
): "work" | "prose" | undefined {
  return groups.find((g) => g.blocks.some((b) => b.index === index))?.kind;
}

describe("groupMessageBlocks streaming narration", () => {
  it("keeps interstitial narration visible as prose while streaming", () => {
    const blocks: ContentBlock[] = [
      toolStart("a"),
      toolResult("a"),
      text("I will list the available documents to gather their IDs."),
    ];

    const streaming = groupMessageBlocks(blocks, true);
    expect(kindOfIndex(streaming.groups, 2)).toBe("prose");
  });

  it("keeps trailing text as prose once the turn has settled (not streaming)", () => {
    const blocks: ContentBlock[] = [
      toolStart("a"),
      toolResult("a"),
      text("Here is the final answer."),
    ];

    const settled = groupMessageBlocks(blocks, false);
    expect(kindOfIndex(settled.groups, 2)).toBe("prose");
  });

  it("stays consistent across the next tool_start", () => {
    const before: ContentBlock[] = [
      toolStart("a"),
      toolResult("a"),
      text("Now I will check the documents."),
    ];
    const after: ContentBlock[] = [...before, toolStart("b"), toolResult("b")];

    expect(kindOfIndex(groupMessageBlocks(before, true).groups, 2)).toBe("prose");
    expect(kindOfIndex(groupMessageBlocks(after, true).groups, 2)).toBe("prose");
  });

  it("leaves a leading heading before the first tool as prose while streaming", () => {
    // Text emitted before any tool is a real heading, not interstitial
    // setup -- it should stay visible, streaming or not.
    const blocks: ContentBlock[] = [
      text("# Investigation plan"),
      toolStart("a"),
      toolResult("a"),
    ];
    expect(kindOfIndex(groupMessageBlocks(blocks, true).groups, 0)).toBe(
      "prose",
    );
  });

  it("keeps a trailing error visible as prose even while streaming", () => {
    const blocks: ContentBlock[] = [
      toolStart("a"),
      toolResult("a"),
      {
        type: "error",
        message: "boom",
        detail: null,
        kind: "internal",
        autoRetry: false,
      },
    ];
    expect(kindOfIndex(groupMessageBlocks(blocks, true).groups, 2)).toBe(
      "prose",
    );
  });

  it("keeps adjacent tool calls together in a work group", () => {
    const blocks: ContentBlock[] = [
      text("Checking."),
      toolStart("a"),
      toolResult("a"),
      toolStart("b"),
      toolResult("b"),
      text("Done."),
    ];

    const groups = groupMessageBlocks(blocks, false).groups;

    expect(groups.map((group) => group.kind)).toEqual(["prose", "work", "prose"]);
    expect(groups[1].toolCallCount).toBe(2);
  });
});
