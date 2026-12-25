import { describe, expect, it } from "vitest";

import type { ContentBlock } from "@/hooks/useResearchStream";

import { deliveredArtifactsFromBlocks } from "./deliveredArtifacts";

function deliveryBlock(
  asset: Record<string, unknown>,
  overrides: Partial<Extract<ContentBlock, { type: "tool_result" }>> = {},
): ContentBlock {
  return {
    type: "tool_result",
    tool: "run_python",
    result: { render_hint: "artifact_materialized", asset },
    toolCallId: "call-1",
    isError: false,
    ...overrides,
  };
}

describe("deliveredArtifactsFromBlocks", () => {
  it("parses the asset payload including the revision version", () => {
    const blocks = [
      deliveryBlock({
        asset_kind: "file",
        asset_id: "a-1",
        display_name: "Memo",
        filename: "memo.docx",
        size_bytes: 512,
        version: 2,
      }),
    ];

    expect(deliveredArtifactsFromBlocks(blocks)).toEqual([
      {
        assetKind: "file",
        assetId: "a-1",
        displayName: "Memo",
        filename: "memo.docx",
        sizeBytes: 512,
        version: 2,
        renderedPages: null,
      },
    ]);
  });

  it("keeps the latest delivery when the same asset is revised in one message", () => {
    const blocks = [
      deliveryBlock({ asset_id: "a-1", filename: "memo.docx", version: 1, size_bytes: 100 }),
      deliveryBlock({ asset_id: "a-1", filename: "memo.docx", version: 2, size_bytes: 140 }),
    ];

    const artifacts = deliveredArtifactsFromBlocks(blocks);
    expect(artifacts).toHaveLength(1);
    expect(artifacts[0].version).toBe(2);
    expect(artifacts[0].sizeBytes).toBe(140);
  });

  it("treats a missing version as null and skips errored or non-artifact results", () => {
    const blocks: ContentBlock[] = [
      deliveryBlock({ asset_id: "a-1", filename: "memo.docx" }),
      deliveryBlock({ asset_id: "a-2", filename: "x.txt" }, { isError: true }),
      {
        type: "tool_result",
        tool: "run_python",
        result: { render_hint: "table", asset: { asset_id: "a-3" } },
        toolCallId: "call-2",
        isError: false,
      },
    ];

    const artifacts = deliveredArtifactsFromBlocks(blocks);
    expect(artifacts).toHaveLength(1);
    expect(artifacts[0].version).toBeNull();
  });
});


it("parses rendered_pages into renderedPages and ignores non-positive", () => {
  const blocks = [
    {
      type: "tool_result",
      isError: false,
      result: {
        render_hint: "artifact_materialized",
        asset: {
          asset_kind: "file",
          asset_id: "a1",
          display_name: "Report",
          filename: "report.docx",
          size_bytes: 1000,
          version: 1,
          rendered_pages: 3,
        },
      },
    },
    {
      type: "tool_result",
      isError: false,
      result: {
        render_hint: "artifact_materialized",
        asset: {
          asset_kind: "file",
          asset_id: "a2",
          display_name: "Note",
          filename: "note.txt",
          size_bytes: 10,
          version: 1,
          rendered_pages: 0,
        },
      },
    },
  ] as never[];
  const artifacts = deliveredArtifactsFromBlocks(blocks);
  expect(artifacts.find((a) => a.assetId === "a1")?.renderedPages).toBe(3);
  expect(artifacts.find((a) => a.assetId === "a2")?.renderedPages).toBeNull();
});
