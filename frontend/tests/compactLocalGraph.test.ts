import { describe, expect, it } from "vitest";

import {
  COMPACT_LOCAL_LAYOUT_MAX_NODES,
  prepareCompactLocalGraph,
  shouldUseCompactLocalLayout,
} from "../src/modules/network-analysis/compactLocalGraph";
import type {
  GraphEdge,
  GraphNode,
} from "../src/modules/network-analysis/types";

function node(id: string): GraphNode {
  return {
    id,
    label: id,
    entity_type: "Organization",
    mention_count: 1,
    source_document_count: 1,
    metrics: {
      degree: 1,
      pagerank: 0.1,
      betweenness: 0,
      community: 1,
    },
    x: 12_000,
    y: -8_000,
    fx: 12_000,
    fy: -8_000,
    color: "#6366f1",
    val: 4,
  };
}

describe("compact local graph layout", () => {
  it("uses a local layout only for bounded non-binary graphs", () => {
    expect(shouldUseCompactLocalLayout(false, 500)).toBe(true);
    expect(shouldUseCompactLocalLayout(true, 500)).toBe(false);
    expect(shouldUseCompactLocalLayout(false, 0)).toBe(false);
    expect(
      shouldUseCompactLocalLayout(
        false,
        COMPACT_LOCAL_LAYOUT_MAX_NODES + 1,
      ),
    ).toBe(false);
  });

  it("removes inherited projection coordinates without mutating API data", () => {
    const source = node("source");
    const target = node("target");
    const edge: GraphEdge = {
      id: "edge",
      source: { id: source.id } as unknown as string,
      target: { id: target.id } as unknown as string,
      relationship_type: "related_to",
    };

    const compact = prepareCompactLocalGraph([source, target], [edge]);

    expect(compact.nodes).toHaveLength(2);
    expect(compact.nodes[0]).not.toHaveProperty("x");
    expect(compact.nodes[0]).not.toHaveProperty("y");
    expect(compact.nodes[0]).not.toHaveProperty("fx");
    expect(compact.nodes[0]).not.toHaveProperty("fy");
    expect(compact.edges[0]).toMatchObject({
      source: "source",
      target: "target",
    });
    expect(source).toMatchObject({ x: 12_000, y: -8_000 });
    expect(edge.source).toEqual({ id: "source" });
  });
});
