import { describe, expect, it } from "vitest";
import { filterEntityPayload } from "../src/modules/network-analysis/network-shape-utils";
import type {
  GraphEdge,
  GraphNode,
} from "../src/modules/network-analysis/types";

function makeNode(
  overrides: Partial<GraphNode> & Pick<GraphNode, "id" | "entity_type">,
): GraphNode {
  return {
    label: overrides.id,
    properties: {},
    mention_count: 1,
    source_document_count: 0,
    metrics: { degree: 0, pagerank: 0, betweenness: 0, community: 0 },
    ...overrides,
  };
}

function makeEdge(
  id: string,
  source: string,
  target: string,
  type: string = "rel",
): GraphEdge {
  return { id, source, target, relationship_type: type };
}

const DEFAULT_FILTERS = {
  entity_types: [],
  relationship_types: [],
  min_mention_count: 0,
  max_nodes: 0,
  center_entity_ids: [],
  hops: 1,
};

describe("filterEntityPayload", () => {
  it("returns the full snapshot when no filters narrow", () => {
    const nodes = [
      makeNode({ id: "a", entity_type: "person", mention_count: 5 }),
      makeNode({ id: "b", entity_type: "place", mention_count: 3 }),
    ];
    const edges = [makeEdge("e1", "a", "b")];
    const result = filterEntityPayload(nodes, edges, DEFAULT_FILTERS);
    expect(result.nodes).toHaveLength(2);
    expect(result.edges).toHaveLength(1);
    expect(result.meta.type_counts).toEqual({ person: 1, place: 1 });
    expect(result.meta.relationship_type_counts).toEqual({ rel: 1 });
  });

  it("filters by entity_types AND drops orphan edges", () => {
    const nodes = [
      makeNode({ id: "a", entity_type: "person" }),
      makeNode({ id: "b", entity_type: "place" }),
      makeNode({ id: "c", entity_type: "person" }),
    ];
    const edges = [makeEdge("e1", "a", "b"), makeEdge("e2", "a", "c")];
    const result = filterEntityPayload(nodes, edges, {
      ...DEFAULT_FILTERS,
      entity_types: ["person"],
    });
    expect(result.nodes.map((n) => n.id).sort()).toEqual(["a", "c"]);
    expect(result.edges.map((e) => e.id)).toEqual(["e2"]);
  });

  it("filters by relationship_types and drops resulting orphans", () => {
    const nodes = [
      makeNode({ id: "a", entity_type: "x" }),
      makeNode({ id: "b", entity_type: "x" }),
      makeNode({ id: "c", entity_type: "x" }),
    ];
    const edges = [
      makeEdge("e1", "a", "b", "knows"),
      makeEdge("e2", "a", "c", "works_with"),
    ];
    const result = filterEntityPayload(nodes, edges, {
      ...DEFAULT_FILTERS,
      relationship_types: ["knows"],
    });
    expect(result.edges.map((e) => e.id)).toEqual(["e1"]);
  });

  it("drops nodes below min_mention_count", () => {
    const nodes = [
      makeNode({ id: "a", entity_type: "x", mention_count: 1 }),
      makeNode({ id: "b", entity_type: "x", mention_count: 5 }),
    ];
    const result = filterEntityPayload(nodes, [], {
      ...DEFAULT_FILTERS,
      min_mention_count: 3,
    });
    expect(result.nodes.map((n) => n.id)).toEqual(["b"]);
  });

  it("BFS keeps only nodes within hops of the center", () => {
    const nodes = [
      makeNode({ id: "a", entity_type: "x" }),
      makeNode({ id: "b", entity_type: "x" }),
      makeNode({ id: "c", entity_type: "x" }),
      makeNode({ id: "d", entity_type: "x" }),
    ];
    const edges = [
      makeEdge("e1", "a", "b"),
      makeEdge("e2", "b", "c"),
      makeEdge("e3", "c", "d"),
    ];
    const result = filterEntityPayload(nodes, edges, {
      ...DEFAULT_FILTERS,
      center_entity_ids: ["a"],
      hops: 1,
    });
    expect(result.nodes.map((n) => n.id).sort()).toEqual(["a", "b"]);
  });

  it("returns empty when the center is filtered out by other criteria", () => {
    const nodes = [
      makeNode({ id: "a", entity_type: "person" }),
      makeNode({ id: "b", entity_type: "person" }),
    ];
    const result = filterEntityPayload(nodes, [], {
      ...DEFAULT_FILTERS,
      entity_types: ["place"],
      center_entity_ids: ["a"],
    });
    expect(result.nodes).toHaveLength(0);
  });

  it("max_nodes caps by PageRank descending", () => {
    const nodes = [
      makeNode({
        id: "low",
        entity_type: "x",
        metrics: { degree: 0, pagerank: 0.1, betweenness: 0, community: 0 },
      }),
      makeNode({
        id: "mid",
        entity_type: "x",
        metrics: { degree: 0, pagerank: 0.5, betweenness: 0, community: 0 },
      }),
      makeNode({
        id: "high",
        entity_type: "x",
        metrics: { degree: 0, pagerank: 0.9, betweenness: 0, community: 0 },
      }),
    ];
    const result = filterEntityPayload(nodes, [], {
      ...DEFAULT_FILTERS,
      max_nodes: 2,
    });
    expect(result.nodes.map((n) => n.id).sort()).toEqual(["high", "mid"]);
  });

  it("meta counts reflect the unfiltered snapshot", () => {
    const nodes = [
      makeNode({ id: "a", entity_type: "person" }),
      makeNode({ id: "b", entity_type: "place" }),
      makeNode({ id: "c", entity_type: "person" }),
    ];
    const result = filterEntityPayload(nodes, [], {
      ...DEFAULT_FILTERS,
      entity_types: ["person"],
    });
    expect(result.nodes).toHaveLength(2);
    // type_counts must show every available bucket so the side panel
    // can list "place" as a togglable filter even when it's not in
    // the current result set.
    expect(result.meta.type_counts).toEqual({
      person: 2,
      place: 1,
    });
  });
});
