import { describe, expect, it } from "vitest";
import { buildBinaryGpuScene } from "./binaryGpuScene";
import {
  AMBIENT_LABEL_BUDGET,
  PINNED_LABEL_BUDGET,
} from "@lodge-labs/gpu-graph";
import type { GraphNode } from "./types";

function makeNode(index: number, val: number): GraphNode {
  return {
    id: `n${index}`,
    label: `Node ${index}`,
    entity_type: "person",
    mention_count: 1,
    source_document_count: 1,
    metrics: { degree: 1, pagerank: 0, betweenness: 0, community: 0 },
    x: index,
    y: 0,
    val,
  };
}

describe("ambient label budget (all-labels path)", () => {
  it("caps ambient labels to the largest nodes and never drops priority labels", () => {
    // More labeled nodes than the budget, ascending size. includeAllLabels
    // would paint every name; only AMBIENT_LABEL_BUDGET of them become
    // candidates, plus the selected node regardless of its size.
    //
    // The budget ranks on degree first and these nodes have no edges, so they
    // all tie at zero and the radius tiebreak decides -- which is what makes
    // "largest survives" still the right assertion here.
    const nodes = Array.from({ length: AMBIENT_LABEL_BUDGET + 100 }, (_, i) =>
      makeNode(i, 1 + i),
    );
    const scene = buildBinaryGpuScene({
      nodes,
      edges: [],
      highlightedPath: [],
      selectedNodeId: "n0", // the SMALLEST node -- must still be labeled
      includeAllLabels: true,
    });
    expect(scene.labels.length).toBe(AMBIENT_LABEL_BUDGET + 1);
    const ids = new Set(scene.labels.map((label) => label.id));
    expect(ids.has("n0")).toBe(true); // priority (selected) survives the cap
    expect(ids.has(`n${AMBIENT_LABEL_BUDGET + 99}`)).toBe(true); // largest ambient
    expect(ids.has("n1")).toBe(false); // small ambient node is not
  });

  it("bounds priority labels, which skip the overlap filter", () => {
    // "Selection and highlights always render" was an unbounded licence: the
    // highlight commands set highlightedNodeIds from arbitrary entity-id
    // lists, and pinned labels are drawn through everything else, so a large
    // highlight reintroduced the smear via the one tier that cannot be
    // filtered.
    const nodes = Array.from({ length: 500 }, (_, i) => makeNode(i, 1 + i));
    const scene = buildBinaryGpuScene({
      nodes,
      edges: [],
      highlightedPath: [],
      highlightedNodeIds: nodes.map((node) => String(node.id)),
      selectedNodeId: null,
      includeAllLabels: false,
    });

    expect(scene.labels.length).toBe(PINNED_LABEL_BUDGET);
    expect(scene.labels.every((label) => label.rank.tier === "pinned")).toBe(
      true,
    );
  });

  it("leaves small graphs fully labeled when under the budget", () => {
    const nodes = Array.from({ length: 40 }, (_, i) => makeNode(i, 4));
    const scene = buildBinaryGpuScene({
      nodes,
      edges: [],
      highlightedPath: [],
      selectedNodeId: null,
      includeAllLabels: true,
    });
    expect(scene.labels.length).toBe(40);
  });
});
