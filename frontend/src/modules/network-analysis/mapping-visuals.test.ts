import { describe, expect, it } from "vitest";

import { styleEntityNodes, styleMappingNodes } from "./mapping-visuals";
import { withNodeSizes } from "./network-visual-metrics";
import type { GraphNode } from "./types";

const NODES = [
  { id: "hub", score: 10 },
  { id: "a", score: 1 },
  { id: "b", score: 5 },
];
const EDGES = [
  { source: "hub", target: "a" },
  { source: "hub", target: "b" },
];
const NO_BINDINGS = { color_by_col: null, size_by_col: null };

function sizes(nodes: GraphNode[]): Record<string, number | undefined> {
  return Object.fromEntries(nodes.map((node) => [node.id, node.val]));
}

describe("mapping node sizing", () => {
  it("leaves size to the pane's size mode, uniform by default", () => {
    const styled = styleMappingNodes(NODES, EDGES, NO_BINDINGS);
    expect(styled.sizedByColumn).toBe(false);
    // Connection counts stay available to "Size by connections" and the
    // detail panel either way.
    expect(styled.nodes[0].metrics.degree).toBe(2);
    const uniform = sizes(withNodeSizes(styled.nodes, "uniform"));
    expect(uniform.hub).toBe(uniform.a);
    expect(uniform.a).toBe(uniform.b);
  });

  it("sizes by connections when asked", () => {
    const styled = styleMappingNodes(NODES, EDGES, NO_BINDINGS);
    const val = sizes(withNodeSizes(styled.nodes, "degree"));
    expect(val.hub).toBeGreaterThan(val.a ?? 0);
    expect(val.a).toBe(val.b);
  });

  it("keeps a numeric size_by_col", () => {
    const styled = styleMappingNodes(NODES, EDGES, {
      color_by_col: null,
      size_by_col: "score",
    });
    const val = sizes(styled.nodes);
    expect(styled.sizedByColumn).toBe(true);
    expect(val.hub).toBeGreaterThan(val.b ?? 0);
    expect(val.b).toBeGreaterThan(val.a ?? 0);
  });

  it("does not claim column sizing when size_by_col is not numeric", () => {
    const styled = styleMappingNodes(
      NODES.map((node) => ({ ...node, score: String(node.score) })),
      EDGES,
      { color_by_col: null, size_by_col: "score" },
    );
    expect(styled.sizedByColumn).toBe(false);
  });
});

describe("entity node sizing", () => {
  const entity = (id: string, pagerank: number): GraphNode => ({
    id,
    label: id,
    entity_type: "entity",
    mention_count: 0,
    source_document_count: 0,
    metrics: { degree: 0, pagerank, betweenness: 0, community: 0 },
  });

  it("colours without sizing, then sizes uniformly or by a metric", () => {
    const styled = styleEntityNodes([entity("hub", 0.9), entity("leaf", 0.1)]);
    expect(styled[0].color).toBeDefined();
    const uniform = sizes(withNodeSizes(styled, "uniform"));
    expect(uniform.hub).toBe(uniform.leaf);
    const ranked = sizes(withNodeSizes(styled, "pagerank"));
    expect(ranked.hub).toBeGreaterThan(ranked.leaf ?? 0);
  });
});
