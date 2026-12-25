import { describe, expect, it } from "vitest";
import {
  CATEGORICAL_PALETTE,
  hashToColor,
  styleEntityNodes,
  styleMappingNodes,
} from "../src/modules/network-analysis/mapping-visuals";
import { withNodeSizes } from "../src/modules/network-analysis/network-visual-metrics";
import type { GraphNode } from "../src/modules/network-analysis/types";

describe("hashToColor", () => {
  it("returns neutral gray for null / undefined / empty", () => {
    expect(hashToColor(null)).toBe("#6b7280");
    expect(hashToColor(undefined)).toBe("#6b7280");
    expect(hashToColor("")).toBe("#6b7280");
  });

  it("returns a palette color for a non-empty value", () => {
    expect(CATEGORICAL_PALETTE).toContain(hashToColor("engineering"));
  });

  it("is deterministic across calls", () => {
    expect(hashToColor("biology")).toBe(hashToColor("biology"));
  });

  it("buckets distinct strings into (usually) distinct colors", () => {
    const colors = new Set([
      hashToColor("alpha"),
      hashToColor("beta"),
      hashToColor("gamma"),
      hashToColor("delta"),
    ]);
    // Hash-based bucketing makes collisions possible but rare with 15 slots.
    expect(colors.size).toBeGreaterThan(1);
  });
});

describe("styleMappingNodes", () => {
  it("leaves size to the pane, which can size by degree, when size_by_col is absent", () => {
    const result = styleMappingNodes(
      [{ id: "a" }, { id: "b" }, { id: "c" }],
      [
        { source: "a", target: "b" },
        { source: "a", target: "c" },
      ],
      { color_by_col: null, size_by_col: null },
    );
    expect(result.sizedByColumn).toBe(false);
    const byId = new Map(
      withNodeSizes(result.nodes, "degree").map((n) => [n.id, n]),
    );
    // "a" has degree 2, "b"/"c" have degree 1 -> a is larger.
    expect((byId.get("a")!.val ?? 0) > (byId.get("b")!.val ?? 0)).toBe(true);
    expect(byId.get("a")!.metrics.degree).toBe(2);
  });

  it("applies hash-based colors when color_by_col is set", () => {
    const result = styleMappingNodes(
      [
        { id: "a", dept: "eng" },
        { id: "b", dept: "bio" },
      ],
      [],
      { color_by_col: "dept", size_by_col: null },
    );
    const a = result.nodes.find((n) => n.id === "a")!;
    expect(a.color).toBe(hashToColor("eng"));
  });

  it("linearly scales sizes when size_by_col is numeric", () => {
    const result = styleMappingNodes(
      [
        { id: "a", pop: 1 },
        { id: "b", pop: 100 },
      ],
      [],
      { color_by_col: null, size_by_col: "pop" },
    );
    const [small, large] = [
      result.nodes.find((n) => n.id === "a")!.val ?? 0,
      result.nodes.find((n) => n.id === "b")!.val ?? 0,
    ];
    expect(large).toBeGreaterThan(small);
  });

  it("leaves size to the pane when size_by_col is non-numeric", () => {
    const result = styleMappingNodes(
      [
        { id: "a", tag: "x" },
        { id: "b", tag: "y" },
      ],
      [{ source: "a", target: "b" }],
      { color_by_col: null, size_by_col: "tag" },
    );
    expect(result.sizedByColumn).toBe(false);
    // Both ids have degree 1 here, so sizing by degree gives them equal size.
    const [a, b] = withNodeSizes(result.nodes, "degree");
    expect(Number.isFinite(a.val)).toBe(true);
    expect(a.val).toBe(b.val);
  });

  it("produces GraphEdge-shaped rows", () => {
    const result = styleMappingNodes(
      [{ id: "a" }, { id: "b" }],
      [{ source: "a", target: "b" }],
      { color_by_col: null, size_by_col: null },
    );
    expect(result.edges).toHaveLength(1);
    expect(result.edges[0]).toMatchObject({
      source: "a",
      target: "b",
      relationship_type: "edge",
    });
  });
});

describe("styleEntityNodes", () => {
  function makeNode(
    overrides: Partial<GraphNode> & Pick<GraphNode, "id" | "entity_type">,
  ): GraphNode {
    return {
      label: overrides.id,
      properties: {},
      mention_count: 0,
      source_document_count: 0,
      metrics: { degree: 0, pagerank: 0, betweenness: 0, community: 0 },
      ...overrides,
    };
  }

  it("colors nodes by entity type from the shared palette", () => {
    const result = styleEntityNodes([
      makeNode({ id: "a", entity_type: "Person" }),
      makeNode({ id: "b", entity_type: "Person" }),
      makeNode({ id: "c", entity_type: "Place" }),
    ]);
    const [a, b, c] = result;
    expect(a.color).toBe(b.color);
    expect(a.color).not.toBe(c.color);
    expect(CATEGORICAL_PALETTE).toContain(a.color!);
  });

  it("scales val by the configured size metric", () => {
    const result = styleEntityNodes(
      [
        makeNode({
          id: "low",
          entity_type: "T",
          metrics: { degree: 1, pagerank: 0.1, betweenness: 0, community: 0 },
        }),
        makeNode({
          id: "high",
          entity_type: "T",
          metrics: { degree: 10, pagerank: 0.9, betweenness: 0, community: 0 },
        }),
      ],
      { sizeMetric: "pagerank" },
    );
    const [low, high] = withNodeSizes(result, "pagerank");
    expect((high.val ?? 0) > (low.val ?? 0)).toBe(true);
  });

  it("falls back to community palette when colorMode is community", () => {
    const result = styleEntityNodes(
      [
        makeNode({
          id: "a",
          entity_type: "T",
          metrics: { degree: 0, pagerank: 0, betweenness: 0, community: 1 },
        }),
        makeNode({
          id: "b",
          entity_type: "T",
          metrics: { degree: 0, pagerank: 0, betweenness: 0, community: 2 },
        }),
      ],
      { colorMode: "community" },
    );
    expect(result[0].color).not.toBe(result[1].color);
  });
});
