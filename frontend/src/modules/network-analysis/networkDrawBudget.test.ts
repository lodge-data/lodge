import { describe, expect, it } from "vitest";
import { buildBinaryGpuScene } from "./binaryGpuScene";
import type { BinaryGpuScene } from "./binaryGpuScene";
import type { GraphEdge, GraphNode } from "./types";
import {
  applyDrawBudget,
  pinnedIndicesForIds,
  sceneNodeRanks,
  selectDrawNodeIndices,
} from "./networkDrawBudget";

function makeNode(
  index: number,
  x: number,
  y: number,
  lodRank: number,
): GraphNode {
  return {
    id: `n${index}`,
    label: `Node ${index}`,
    entity_type: "person",
    mention_count: 1,
    source_document_count: 1,
    metrics: { degree: 1, pagerank: 0, betweenness: 0, community: 0 },
    x,
    y,
    lod_rank: lodRank,
    val: 4,
  };
}

function makeEdge(source: number, target: number): GraphEdge {
  return {
    id: `e${source}-${target}`,
    source: `n${source}`,
    target: `n${target}`,
    relationship_type: "related",
  };
}

function buildScene(nodes: GraphNode[], edges: GraphEdge[]): BinaryGpuScene {
  return buildBinaryGpuScene({
    nodes,
    edges,
    highlightedPath: [],
    selectedNodeId: null,
    includeAllLabels: false,
  });
}

describe("selectDrawNodeIndices", () => {
  it("returns null (no filtering) when visible nodes fit the budget", () => {
    const nodes = [makeNode(0, 0, 0, 0), makeNode(1, 1, 1, 1)];
    const scene = buildScene(nodes, []);
    const ranks = sceneNodeRanks(nodes, null, scene.nodeCount);
    expect(selectDrawNodeIndices(scene, ranks, null, new Set(), 10)).toBeNull();
  });

  it("keeps the lowest-rank (most important) nodes when over budget", () => {
    // 10 nodes, ranks 0..9, budget 4 -> ranks 0..3 selected.
    const nodes = Array.from({ length: 10 }, (_, i) =>
      makeNode(i, i, 0, 9 - i),
    );
    const scene = buildScene(nodes, []);
    const ranks = sceneNodeRanks(nodes, null, scene.nodeCount);
    const selected = selectDrawNodeIndices(scene, ranks, null, new Set(), 4);
    expect(selected).not.toBeNull();
    const selectedRanks = [...selected!].map((index) => ranks[index]);
    expect(selectedRanks.sort((a, b) => a - b)).toEqual([0, 1, 2, 3]);
  });

  it("reserves draw capacity for complete edge endpoints", () => {
    const nodes = Array.from({ length: 12 }, (_, i) =>
      makeNode(i, i, 0, i),
    );
    const scene = buildScene(nodes, [makeEdge(10, 11)]);
    const ranks = sceneNodeRanks(nodes, null, scene.nodeCount);
    const selected = selectDrawNodeIndices(scene, ranks, null, new Set(), 4);
    expect(selected).not.toBeNull();
    const ids = [...selected!].map((index) => scene.getNodeId(index));
    expect(ids).toContain("n10");
    expect(ids).toContain("n11");
    expect(applyDrawBudget(scene, selected!).edgeWidths.length).toBe(1);
  });

  it("keeps connected hub branches instead of only disjoint edge pairs", () => {
    const nodes = Array.from({ length: 12 }, (_, i) =>
      makeNode(i, i, 0, i),
    );
    const scene = buildScene(nodes, [
      makeEdge(10, 11),
      makeEdge(10, 9),
      makeEdge(10, 8),
    ]);
    const ranks = sceneNodeRanks(nodes, null, scene.nodeCount);
    const selected = selectDrawNodeIndices(scene, ranks, null, new Set(), 6)!;
    const draw = applyDrawBudget(scene, selected);
    expect(draw.edgeWidths.length).toBe(3);
  });

  it("budgets within the viewport bounds only", () => {
    // 6 in-view nodes (x 0..5) + 4 far-away more-important nodes. Budget 3:
    // the far nodes are outside the bbox so the top 3 IN VIEW win.
    const inView = Array.from({ length: 6 }, (_, i) =>
      makeNode(i, i, 0, 100 + i),
    );
    const farAway = Array.from({ length: 4 }, (_, i) =>
      makeNode(6 + i, 10_000, 10_000, i),
    );
    const nodes = [...inView, ...farAway];
    const scene = buildScene(nodes, []);
    const ranks = sceneNodeRanks(nodes, null, scene.nodeCount);
    const bounds = { minX: -1, minY: -1, maxX: 6, maxY: 1 };
    const selected = selectDrawNodeIndices(scene, ranks, bounds, new Set(), 3);
    expect(selected).not.toBeNull();
    const ids = [...selected!].map((index) => scene.getNodeId(index)).sort();
    expect(ids).toEqual(["n0", "n1", "n2"]);
  });

  it("always includes pinned nodes on top of the budget", () => {
    const nodes = Array.from({ length: 10 }, (_, i) => makeNode(i, i, 0, i));
    const scene = buildScene(nodes, []);
    const ranks = sceneNodeRanks(nodes, null, scene.nodeCount);
    const pinned = pinnedIndicesForIds(scene, ["n9"]);
    const selected = selectDrawNodeIndices(scene, ranks, null, pinned, 3);
    expect(selected).not.toBeNull();
    const ids = [...selected!].map((index) => scene.getNodeId(index));
    expect(ids).toContain("n9");
    expect(selected!.length).toBe(4); // budget 3 + 1 pinned
  });

  it("keeps ALL out-of-view pinned nodes even when the budget saturates in view", () => {
    // Regression: allocation must be min(visible, budget) + pinned.size, not
    // min(visible, budget + pinned.size) -- otherwise pinned nodes panned
    // offscreen silently fail to append (TypedArray writes past the end are
    // no-ops) and their selection rings vanish.
    const inView = Array.from({ length: 8 }, (_, i) => makeNode(i, i, 0, i));
    const offscreen = Array.from({ length: 4 }, (_, i) =>
      makeNode(8 + i, 5_000 + i, 5_000, 100 + i),
    );
    const nodes = [...inView, ...offscreen];
    const scene = buildScene(nodes, []);
    const ranks = sceneNodeRanks(nodes, null, scene.nodeCount);
    const bounds = { minX: -1, minY: -1, maxX: 10, maxY: 1 };
    const pinned = pinnedIndicesForIds(scene, ["n8", "n9", "n10", "n11"]);
    const selected = selectDrawNodeIndices(scene, ranks, bounds, pinned, 5);
    expect(selected).not.toBeNull();
    const ids = [...selected!].map((index) => scene.getNodeId(index));
    for (const id of ["n8", "n9", "n10", "n11"]) expect(ids).toContain(id);
    expect(selected!.length).toBe(9); // 5 budget + 4 pinned
  });

  it("excludes hidden (radius 0) nodes even at the lowest threshold", () => {
    const nodes = Array.from({ length: 8 }, (_, i) => makeNode(i, i, 0, i));
    const scene = buildBinaryGpuScene({
      nodes,
      edges: [],
      highlightedPath: [],
      selectedNodeId: null,
      includeAllLabels: false,
      hiddenIds: new Set(["n0", "n1"]),
    });
    const ranks = sceneNodeRanks(nodes, null, scene.nodeCount);
    const selected = selectDrawNodeIndices(scene, ranks, null, new Set(), 4);
    expect(selected).not.toBeNull();
    const ids = [...selected!].map((index) => scene.getNodeId(index));
    expect(ids).not.toContain("n0");
    expect(ids).not.toContain("n1");
  });
});

describe("screen-coverage cap", () => {
  it("caps by projected area at deep zoom, keeping the most important nodes", () => {
    // 600 nodes in a tiny world window rendered at a huge pixel scale: every
    // node clamps to the max screen radius, so the area cap (not the count
    // cap) must bind, and only the lowest-rank nodes survive.
    const nodes = Array.from({ length: 600 }, (_, i) =>
      makeNode(i, (i % 30) * 0.1, Math.floor(i / 30) * 0.1, i),
    );
    const scene = buildScene(nodes, []);
    const ranks = sceneNodeRanks(nodes, null, scene.nodeCount);
    const bounds = { minX: -1, minY: -1, maxX: 4, maxY: 3 };
    const viewport = { width: 1500, height: 950 };
    const selected = selectDrawNodeIndices(
      scene,
      ranks,
      bounds,
      new Set(),
      3_500,
      viewport,
    );
    expect(selected).not.toBeNull();
    // 28% of 1500x950 at 34px max radius => ~110 nodes, far below the count cap.
    expect(selected!.length).toBeLessThan(200);
    expect(selected!.length).toBeGreaterThan(50);
    // Rank priority preserved: every selected rank is below every culled rank.
    const selectedRanks = new Set([...selected!].map((index) => ranks[index]));
    const maxSelected = Math.max(...selectedRanks);
    expect(maxSelected).toBeLessThan(selected!.length + 32); // ~contiguous top block
  });

  it("still passes small scenes through untouched when coverage is low", () => {
    const nodes = Array.from({ length: 50 }, (_, i) =>
      makeNode(i, i * 100, 0, i),
    );
    const scene = buildScene(nodes, []);
    const ranks = sceneNodeRanks(nodes, null, scene.nodeCount);
    const bounds = { minX: -10, minY: -10, maxX: 5000, maxY: 10 };
    const viewport = { width: 1500, height: 950 };
    expect(
      selectDrawNodeIndices(scene, ranks, bounds, new Set(), 3_500, viewport),
    ).toBeNull();
  });
});

describe("applyDrawBudget", () => {
  it("gathers node buffers and keeps only edges with both endpoints drawn", () => {
    const nodes = Array.from({ length: 6 }, (_, i) => makeNode(i, i, i, i));
    // n0-n1 (both drawn), n0-n5 (n5 culled), n4-n5 (both culled)
    const edges = [makeEdge(0, 1), makeEdge(0, 5), makeEdge(4, 5)];
    const scene = buildScene(nodes, edges);
    const ranks = sceneNodeRanks(nodes, null, scene.nodeCount);
    const selected = selectDrawNodeIndices(scene, ranks, null, new Set(), 3)!;
    const draw = applyDrawBudget(scene, selected);

    expect(draw.nodeCount).toBe(3);
    expect(draw.edgeWidths.length).toBe(1);
    // The surviving edge connects n0 and n1 via REMAPPED draw indices.
    const source = draw.getNodeId(draw.edgeSourceNodeIndices[0]);
    const target = draw.getNodeId(draw.edgeTargetNodeIndices[0]);
    expect([source, target].sort()).toEqual(["n0", "n1"]);
  });

  it("round-trips ids: getNodeIndexById(getNodeId(i)) === i", () => {
    const nodes = Array.from({ length: 20 }, (_, i) => makeNode(i, i, 0, i));
    const scene = buildScene(nodes, []);
    const ranks = sceneNodeRanks(nodes, null, scene.nodeCount);
    const selected = selectDrawNodeIndices(scene, ranks, null, new Set(), 5)!;
    const draw = applyDrawBudget(scene, selected);
    for (let drawIndex = 0; drawIndex < draw.nodeCount; drawIndex += 1) {
      const id = draw.getNodeId(drawIndex);
      expect(draw.getNodeIndexById(id)).toBe(drawIndex);
      // Ids resolve back into the ORIGINAL scene too (picking, overlays).
      expect(scene.getNodeIndexById(id)).toBe(selected[drawIndex]);
    }
  });

  it("keeps the FULL scene bounds so auto-fit frames the whole graph", () => {
    const nodes = Array.from({ length: 10 }, (_, i) =>
      makeNode(i, i * 100, 0, i),
    );
    const scene = buildScene(nodes, []);
    const ranks = sceneNodeRanks(nodes, null, scene.nodeCount);
    const selected = selectDrawNodeIndices(scene, ranks, null, new Set(), 2)!;
    const draw = applyDrawBudget(scene, selected);
    expect(draw.bounds).toEqual(scene.bounds);
  });

  it("reports drawn counts in nodeStats/edgeStats", () => {
    const nodes = Array.from({ length: 10 }, (_, i) => makeNode(i, i, 0, i));
    const edges = [makeEdge(0, 1), makeEdge(8, 9)];
    const scene = buildScene(nodes, edges);
    const ranks = sceneNodeRanks(nodes, null, scene.nodeCount);
    const selected = selectDrawNodeIndices(scene, ranks, null, new Set(), 4)!;
    const draw = applyDrawBudget(scene, selected);
    expect(draw.nodeStats.total).toBe(10);
    expect(draw.nodeStats.visible).toBe(4);
    expect(draw.edgeStats.rendered).toBe(1); // n8-n9 culled with its endpoints
  });
});
