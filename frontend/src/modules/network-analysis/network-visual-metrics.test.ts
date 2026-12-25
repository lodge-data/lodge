import { describe, expect, it } from "vitest";
import {
  gpuNodeRadius,
  maxNodeVisualMetricValue,
  nodeVisualMetricValue,
  scaledNodeVisualValue,
} from "./network-visual-metrics";
import type { GraphNode } from "./types";

function graphNode(value: number): GraphNode {
  return {
    id: String(value),
    label: String(value),
    entity_type: "entity",
    mention_count: value,
    source_document_count: 0,
    metrics: {
      degree: value,
      pagerank: value / 100,
      betweenness: 0,
      community: 0,
    },
  };
}

describe("network visual metrics", () => {
  it("computes metric maxima without argument spreading", () => {
    const nodes = Array.from({ length: 150_000 }, (_, index) =>
      graphNode(index),
    );

    expect(maxNodeVisualMetricValue(nodes, "mention_count")).toBe(149_999);
    expect(maxNodeVisualMetricValue(nodes, "degree")).toBe(149_999);
  });

  it("keeps visual metric values finite", () => {
    const node = graphNode(1);
    node.metrics.pagerank = Number.NaN;

    expect(nodeVisualMetricValue(node, "pagerank")).toBe(0);
  });

  it("shares one finite value and radius scale across renderers", () => {
    expect(scaledNodeVisualValue(5, 10)).toBe(12);
    expect(gpuNodeRadius(5, 10)).toBeCloseTo(Math.sqrt(12) * 2);
    expect(scaledNodeVisualValue(Number.NaN, 0)).toBe(2);
  });
});

describe("uniform node size", () => {
  it("gives every node the same visual value, whatever its metrics", () => {
    const small = graphNode(1);
    const hub = graphNode(500);
    const max = maxNodeVisualMetricValue([small, hub], "uniform");
    expect(
      scaledNodeVisualValue(nodeVisualMetricValue(small, "uniform"), max),
    ).toBe(scaledNodeVisualValue(nodeVisualMetricValue(hub, "uniform"), max));
  });
});
