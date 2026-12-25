import { describe, expect, it } from "vitest";

import {
  FORCE_RENDER_MAX_NODES,
  GPU_RENDER_MAX_NODES,
  edgeWindowForNodeBudget,
  focusWindowPatch,
  hiddenWindowCounts,
  nextNodeWindowSize,
  shouldLoadFocusWindow,
} from "../src/modules/network-analysis/network-window";
import type { GraphMeta } from "../src/modules/network-analysis/types";

describe("network graph window helpers", () => {
  it("derives bounded edge budgets from node windows", () => {
    expect(edgeWindowForNodeBudget(10)).toBe(1_000);
    expect(edgeWindowForNodeBudget(500)).toBe(6_000);
    expect(edgeWindowForNodeBudget(50_000)).toBe(200_000);
  });

  it("steps through supported node window sizes", () => {
    expect(nextNodeWindowSize(100, GPU_RENDER_MAX_NODES)).toBe(250);
    expect(nextNodeWindowSize(500, GPU_RENDER_MAX_NODES)).toBe(1_000);
    expect(nextNodeWindowSize(4_000, GPU_RENDER_MAX_NODES)).toBe(5_000);
    expect(nextNodeWindowSize(5_000, FORCE_RENDER_MAX_NODES)).toBeNull();
  });

  it("computes hidden graph counts defensively", () => {
    const meta: GraphMeta = {
      total_entities: 1_000,
      total_relationships: 10_000,
      returned_nodes: 100,
      returned_edges: 1_000,
      communities_detected: 4,
      type_counts: {},
      relationship_type_counts: {},
    };

    expect(hiddenWindowCounts(meta, 100, 1_000)).toEqual({
      nodes: 900,
      edges: 9_000,
    });
    expect(hiddenWindowCounts(meta, 1_500, 12_000)).toEqual({
      nodes: 0,
      edges: 0,
    });
    expect(hiddenWindowCounts(null, 100, 1_000)).toEqual({
      nodes: 0,
      edges: 0,
    });
  });

  it("builds a focused graph-window patch around a selected node", () => {
    expect(focusWindowPatch("node-123")).toEqual({
      center_entity_ids: ["node-123"],
      hops: 1,
    });
  });

  it("only asks for a focus window when the node is outside the rendered ids", () => {
    const rendered = new Set(["node-1", "node-2"]);

    expect(shouldLoadFocusWindow(rendered, "node-1")).toBe(false);
    expect(shouldLoadFocusWindow(rendered, "node-3")).toBe(true);
  });
});
